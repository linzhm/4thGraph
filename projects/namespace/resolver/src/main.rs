use std::io;
use namespace_reference::run;

fn main() -> std::process::ExitCode {
    let request = serde_json::from_reader(io::stdin().lock()).map_err(|err| err.to_string());
    match request.and_then(run) {
        Ok(result) => {
            if let Err(err) = serde_json::to_writer(io::stdout().lock(), &result) {
                eprintln!("{err}");
                return std::process::ExitCode::FAILURE;
            }
            println!();
            std::process::ExitCode::SUCCESS
        }
        Err(err) => {
            eprintln!("namespace-reference: {err}");
            std::process::ExitCode::FAILURE
        }
    }
}
