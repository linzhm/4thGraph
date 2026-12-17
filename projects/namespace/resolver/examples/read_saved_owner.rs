use namespace_reference::saved_owner::SavedOwner;
use std::path::Path;
fn main() -> Result<(), Box<dyn std::error::Error>> {
    println!(
        "{}",
        SavedOwner::read(Path::new(
            &std::env::args_os()
                .nth(1)
                .ok_or("expected fixture directory")?
        ))?
        .report()
    );
    Ok(())
}
