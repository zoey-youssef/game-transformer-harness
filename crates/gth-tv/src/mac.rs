//! One request at a time to the Mac's receiver (docs/upload.md): HTTPS to the one certificate
//! the pairing names.

use std::fmt;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::path::Path;
use std::sync::Arc;
use std::time::Duration;

use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::{WebPkiSupportedAlgorithms, verify_tls12_signature, verify_tls13_signature};
use rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use rustls::{
    CertificateError, ClientConfig, ClientConnection, DigitallySignedStruct, SignatureScheme,
    StreamOwned,
};
use serde::Deserialize;
use sha2::{Digest, Sha256};

/// The protocol this speaks, as the pairing names it.
const VERSION: u32 = 1;

const CONNECT_TIMEOUT: Duration = Duration::from_secs(3);
/// The receiver hashes a whole recording before it answers a commit.
const ANSWER_TIMEOUT: Duration = Duration::from_secs(60);
/// An answer is a line of JSON.
const MAX_ANSWER_BYTES: u64 = 64 * 1024;

/// `pairing.json`, from `gth receive pair --file`.
#[derive(Clone, Deserialize)]
pub struct Pairing {
    version: u32,
    host: String,
    port: u16,
    token: String,
    cert_sha256: String,
    /// The Mac's name: where it may be found (`<name>.local`), not shown.
    pub name: String,
}

/// Without the token, which belongs in no log.
impl fmt::Debug for Pairing {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(f, "Pairing({} at {}:{})", self.name, self.host, self.port)
    }
}

impl Pairing {
    /// `None` if there is no file: the player works without a Mac.
    pub fn load(path: &Path) -> Result<Option<Pairing>, String> {
        let text = match std::fs::read_to_string(path) {
            Ok(text) => text,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(error) => return Err(format!("cannot read {}: {error}", path.display())),
        };
        // Only where it's wrong: the parser's message could quote the token.
        let pairing: Pairing = serde_json::from_str(&text).map_err(|error| {
            let (line, column) = (error.line(), error.column());
            format!(
                "{} is no pairing (line {line}, column {column})",
                path.display()
            )
        })?;
        let hex = |text: &str| text.len() == 64 && text.bytes().all(|b| b.is_ascii_hexdigit());
        if pairing.version != VERSION || !hex(&pairing.token) || !hex(&pairing.cert_sha256) {
            return Err(format!("{} is no pairing this can use", path.display()));
        }
        Ok(Some(pairing))
    }
}

/// What a request sends.
pub struct Request<'a> {
    pub method: &'a str,
    /// After `/v1/recordings/`.
    pub path: &'a str,
    /// The bytes and their SHA-256 in hex.
    pub body: Option<(&'a [u8], &'a str)>,
}

/// Whoever answers requests: the Mac, or a test.
pub trait Ask {
    /// The HTTP status and the body, or why there is no answer.
    fn ask(&mut self, request: &Request) -> Result<(u16, Vec<u8>), String>;
}

/// The Mac this player is paired with.
pub struct Mac {
    pairing: Pairing,
    config: Arc<ClientConfig>,
    /// Where it answered last.
    found: Option<SocketAddr>,
}

impl Mac {
    pub fn new(pairing: Pairing) -> Result<Mac, String> {
        let provider = rustls::crypto::ring::default_provider();
        let pin = Pin {
            sha256: pairing.cert_sha256.to_ascii_lowercase(),
            algorithms: provider.signature_verification_algorithms,
        };
        let mut config = ClientConfig::builder_with_provider(Arc::new(provider))
            .with_protocol_versions(&[&rustls::version::TLS13])
            .map_err(|error| error.to_string())?
            .dangerous()
            .with_custom_certificate_verifier(Arc::new(pin))
            .with_no_client_auth();
        config.enable_sni = false;
        Ok(Mac {
            pairing,
            config: Arc::new(config),
            found: None,
        })
    }

    /// Where it may be: where it answered last, where it was paired, and under its name,
    /// since the router may have given it another address. Windows and macOS find names in
    /// `.local` by themselves.
    fn addresses(&self) -> Vec<SocketAddr> {
        let mut all: Vec<SocketAddr> = self.found.into_iter().collect();
        for host in [
            self.pairing.host.clone(),
            format!("{}.local", self.pairing.name),
        ] {
            let found = (host.as_str(), self.pairing.port).to_socket_addrs();
            // The receiver listens on the network's IPv4 address.
            all.extend(found.into_iter().flatten().filter(SocketAddr::is_ipv4));
        }
        let mut seen = Vec::new();
        all.retain(|address| !seen.contains(address) && (seen.push(*address), true).1);
        all
    }

    /// A connection to the Mac itself: the certificate has been checked, nothing sent.
    fn connect(&mut self) -> Result<StreamOwned<ClientConnection, TcpStream>, String> {
        // Of several reasons the first, from the likeliest address.
        let mut why = None;
        for address in self.addresses() {
            match self.connect_to(address) {
                Ok(stream) => {
                    self.found = Some(address);
                    return Ok(stream);
                }
                Err(error) => {
                    let wrong = (error.get_ref())
                        .and_then(|error| error.downcast_ref::<rustls::Error>())
                        .is_some_and(|error| matches!(error, rustls::Error::InvalidCertificate(_)));
                    why.get_or_insert(if wrong {
                        format!("{address} isn't the server this player is paired with")
                    } else {
                        format!("{address}: {error}")
                    });
                }
            }
        }
        Err(why.unwrap_or("the server isn't on the network".into()))
    }

    fn connect_to(
        &self,
        address: SocketAddr,
    ) -> std::io::Result<StreamOwned<ClientConnection, TcpStream>> {
        let mut socket = TcpStream::connect_timeout(&address, CONNECT_TIMEOUT)?;
        socket.set_read_timeout(Some(ANSWER_TIMEOUT))?;
        socket.set_write_timeout(Some(ANSWER_TIMEOUT))?;
        let name = ServerName::IpAddress(address.ip().into());
        let mut tls =
            ClientConnection::new(self.config.clone(), name).map_err(std::io::Error::other)?;
        while tls.is_handshaking() {
            tls.complete_io(&mut socket)?;
        }
        Ok(StreamOwned::new(tls, socket))
    }
}

impl Ask for Mac {
    fn ask(&mut self, request: &Request) -> Result<(u16, Vec<u8>), String> {
        let mut stream = self.connect()?;
        let Request { method, path, body } = request;
        let mut head = format!(
            "{method} /v1/recordings/{path} HTTP/1.1\r\nHost: {}\r\nAuthorization: Bearer {}\r\n\
             Connection: close\r\n",
            self.pairing.name, self.pairing.token
        );
        if let Some((bytes, sha256)) = body {
            head += &format!("Content-Length: {}\r\nX-Sha256: {sha256}\r\n", bytes.len());
        }
        head += "\r\n";
        (stream.write_all(head.as_bytes()))
            .and_then(|()| stream.write_all(body.map_or(&[], |(bytes, _)| bytes)))
            .and_then(|()| stream.flush())
            .map_err(|error| error.to_string())?;
        read_answer(BufReader::new(stream.take(MAX_ANSWER_BYTES)))
    }
}

/// An HTTP answer's status and body, whose length it must give: the connection's end proves
/// nothing, since the receiver doesn't end the TLS part of it.
fn read_answer(mut answer: impl BufRead) -> Result<(u16, Vec<u8>), String> {
    let mut line = || {
        let mut line = String::new();
        match answer.read_line(&mut line) {
            Ok(_) if line.ends_with('\n') => Ok(line.trim_end().to_owned()),
            Ok(_) => Err("the answer was cut short".to_owned()),
            Err(error) => Err(format!("no answer: {error}")),
        }
    };
    let first = line()?;
    let status = (first.strip_prefix("HTTP/1.1 "))
        .and_then(|rest| rest.get(..3)?.parse().ok())
        .ok_or("the answer isn't HTTP")?;
    let mut length = None;
    loop {
        let header = line()?;
        if header.is_empty() {
            break;
        }
        if let Some((name, value)) = header.split_once(':')
            && name.eq_ignore_ascii_case("content-length")
        {
            length = value.trim().parse::<u64>().ok();
        }
    }
    let length = (length.filter(|length| *length <= MAX_ANSWER_BYTES))
        .ok_or("the answer has no usable length")?;
    let mut body = vec![0; length as usize];
    (answer.read_exact(&mut body)).map_err(|error| format!("the answer was cut short: {error}"))?;
    Ok((status, body))
}

/// Accepts one certificate, whoever signed it and whatever name or date it carries, as the
/// phone does.
#[derive(Debug)]
struct Pin {
    sha256: String,
    algorithms: WebPkiSupportedAlgorithms,
}

impl ServerCertVerifier for Pin {
    fn verify_server_cert(
        &self,
        certificate: &CertificateDer,
        _: &[CertificateDer],
        _: &ServerName,
        _: &[u8],
        _: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        if sha256_hex(certificate) == self.sha256 {
            Ok(ServerCertVerified::assertion())
        } else {
            Err(CertificateError::ApplicationVerificationFailure.into())
        }
    }

    // Anyone can show the certificate: these check that the other side has its key.
    fn verify_tls12_signature(
        &self,
        message: &[u8],
        certificate: &CertificateDer,
        signed: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls12_signature(message, certificate, signed, &self.algorithms)
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        certificate: &CertificateDer,
        signed: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls13_signature(message, certificate, signed, &self.algorithms)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.algorithms.supported_schemes()
    }
}

/// The SHA-256 of `bytes` in lowercase hex.
pub fn sha256_hex(bytes: &[u8]) -> String {
    (Sha256::digest(bytes).iter())
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

#[cfg(test)]
mod tests {
    use gth_test_support::TempDir;

    use super::*;

    #[test]
    fn a_pairing_is_checked_and_never_shows_its_token() {
        let dir = TempDir::new("tv-pairing");
        let path = dir.join("pairing.json");
        assert!(Pairing::load(&path).unwrap().is_none());
        let token = "ab".repeat(32);
        let text = |version: u32, token: &str| {
            format!(
                r#"{{"version": {version}, "host": "192.168.1.20", "port": 47873,
                    "token": "{token}", "cert_sha256": "{}", "name": "mac"}}"#,
                "0c".repeat(32)
            )
        };
        std::fs::write(&path, text(1, &token)).unwrap();
        let pairing = Pairing::load(&path).unwrap().unwrap();
        assert_eq!(format!("{pairing:?}"), "Pairing(mac at 192.168.1.20:47873)");
        for bad in [
            text(2, &token),
            text(1, "x"),
            text(1, &token).replace("47873", &format!("\"{token}\"")),
        ] {
            std::fs::write(&path, bad).unwrap();
            let error = Pairing::load(&path).unwrap_err();
            assert!(!error.contains(&token), "{error}");
        }
    }

    #[test]
    fn an_answer_is_read_by_its_length() {
        let read = |text: &str| read_answer(text.as_bytes());
        assert_eq!(
            read("HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\n{}more"),
            Ok((200, b"{}".to_vec()))
        );
        for bad in [
            "",
            "HTTP/1.1 200 OK\r\n",
            "HTTP/1.1 200 OK\r\n\r\n{}",
            "HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n{}",
            "HTTP/1.1 200 OK\r\nContent-Length: 99999999999\r\n\r\n{}",
            "SSH-2.0\r\n\r\n",
        ] {
            assert!(read(bad).is_err(), "{bad:?}");
        }
    }
}
