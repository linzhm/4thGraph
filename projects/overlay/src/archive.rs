//! Single-writer, immutable historical inclusion index. No UTXO currentness.
use super::*;
use std::{fs, io::Write, path::PathBuf};

pub struct Archive {
    directory: PathBuf,
    verifier: Arc<dyn ConfirmationVerifier>,
}
impl Archive {
    pub fn new(directory: PathBuf, verifier: Arc<dyn ConfirmationVerifier>) -> Self {
        Self {
            directory,
            verifier,
        }
    }
}
fn display(id: [u8; 32]) -> String {
    id.iter().map(|b| format!("{b:02x}")).collect()
}
impl TopicManager for Archive {
    fn topic(&self) -> &'static str {
        "tm_confirmed_archive"
    }
    fn admit_first(&self, subject: &Confirmed<'_>) -> Result<(), AdmissionError> {
        use AdmissionError::*;
        let path = self.directory.join(display(subject.txid()));
        if path.exists() {
            return if fs::read(path).map_err(|_| Unavailable)? == subject.beef() {
                Ok(())
            } else {
                Err(Invalid)
            };
        }
        let tmp = path.with_extension("partial");
        let mut file = fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&tmp)
            .map_err(|_| Unavailable)?;
        let result = (|| -> std::io::Result<()> {
            file.write_all(subject.beef())?;
            file.sync_all()?;
            fs::hard_link(&tmp, &path)?;
            fs::File::open(&self.directory)?.sync_all()
        })();
        let _ = fs::remove_file(tmp);
        result.map_err(|_| Unavailable)
    }
}
impl LookupService for Archive {
    fn service(&self) -> &'static str {
        "ls_confirmed_archive"
    }
    fn lookup(&self, q: &Value) -> Result<Answer, LookupError> {
        use LookupError::*;
        let key = q["txid"].as_str().ok_or(Invalid)?;
        if key.len() != 64
            || !key
                .bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
            || q["outputIndex"] != 0
        {
            return Err(Invalid);
        }
        let mut file = match fs::File::open(self.directory.join(key)) {
            Ok(f) => f,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Answer::NoOutputs),
            Err(_) => return Err(Unavailable),
        };
        let mut bytes = Vec::new();
        Read::by_ref(&mut file)
            .take(1048577)
            .read_to_end(&mut bytes)
            .map_err(|_| Unavailable)?;
        if bytes.len() > 1048576
            || display(self.verifier.verify(&bytes).map_err(|_| Unavailable)?) != key
        {
            return Err(Unavailable);
        }
        Ok(Answer::Archived(bytes))
    }
}
