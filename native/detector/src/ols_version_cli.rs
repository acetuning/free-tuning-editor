#[path = "ols.rs"]
mod ols;

use anyhow::{bail, Context, Result};
use serde_json::json;
use std::fs;

pub fn data_areas(path: &std::path::Path, image: &[u8]) -> Result<Option<Vec<(u32, u32)>>> {
    if fs::metadata(path)?.len() > ols::MAX_OLS_SIZE as u64 {
        return Ok(None);
    }
    Ok(ols::project_data_areas(&fs::read(path)?, image))
}

pub fn run(args: &[String]) -> Result<()> {
    if args.len() != 1 && args.len() != 3 {
        bail!("Expected an OLS project path, optionally followed by image index and output path");
    }
    let bytes = fs::read(&args[0]).context("Unable to read OLS project")?;
    let project = ols::extract_ols_images(&bytes)?;
    if args.len() == 3 {
        let index = args[1].parse::<usize>().context("Invalid version index")?;
        let image = project
            .images
            .get(index)
            .context("Version outside the project")?;
        fs::write(&args[2], image).context("Unable to write the selected image")?;
    }
    let original = ols::default_version_index(&project.version_labels);
    println!(
        "{}",
        json!({
            "labels": project.version_labels, "original": original,
            "image_size": project.images[0].len(),
        })
    );
    Ok(())
}
