use serde_json::{json, Value};
use std::error::Error;
use std::io;
use std::path::Path;

#[path = "a2l_reader.rs"]
mod a2l_reader;
#[path = "kp.rs"]
mod kp;
#[path = "ols_maps.rs"]
mod ols_maps;
#[path = "ols_version_cli.rs"]
mod ols_version_cli;
#[path = "records_cli.rs"]
mod records_cli;

pub use ols_version_cli::data_areas as ols_data_areas;

pub fn run(args: &[String]) -> Result<(), Box<dyn Error>> {
    let (kind, rest) = args.split_first().ok_or("missing definition format")?;
    if kind == "images" {
        ols_version_cli::run(rest)?;
        return Ok(());
    }
    if kind == "records" {
        records_cli::run(rest)?;
        return Ok(());
    }
    let [filename] = rest else {
        return Err("expected one definition file".into());
    };
    let path = Path::new(filename);
    let result = match kind.as_str() {
        "a2l" => a2l_reader::read(path)?,
        "kp" => {
            let rows: Vec<Value> = kp::load_kp_maps(path)?
                .iter()
                .map(|m| {
                    json!({
                        "name": m.name, "address": m.field_addr, "rows": m.rows, "cols": m.cols,
                        "axis_x": m.axis_x_addr, "axis_y": m.axis_y_addr
                    })
                })
                .collect();
            json!({"maps": rows})
        }
        "ols" => {
            let (base, maps) = ols_maps::extract_ols_named_maps_with_base(&std::fs::read(path)?)?;
            let rows: Vec<Value> = maps
                .iter()
                .map(|m| {
                    json!({
                            "name": m.name, "description": m.description, "unit": m.unit,
                            "address": m.address, "rows": m.rows, "cols": m.cols,
                            "width": m.data_size, "factor": m.scale, "bias": m.offset,
                    "code":m.cell_code,"signed":m.signed,"x":m.x,"y":m.y
                        })
                })
                .collect();
            json!({"base":base, "maps":rows})
        }
        _ => return Err(format!("unknown definition format {kind}").into()),
    };
    serde_json::to_writer(io::stdout().lock(), &result)?;
    Ok(())
}
