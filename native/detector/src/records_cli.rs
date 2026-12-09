use anyhow::{bail, Context, Result};
use std::fs::File;
use std::io::{BufWriter, Write};

/// Keep only explicitly supplied ranges. Gaps are meaningful during import.
pub fn run(args: &[String]) -> Result<()> {
    if args.len() != 3 {
        bail!("Expected format, input file and output file");
    }
    let text = std::fs::read_to_string(&args[1]).context("Unable to read address records")?;
    let records = match args[0].as_str() {
        "ihex" => decode_intel_hex_lines(text.lines())?,
        "srec" => decode_srec_lines(text.lines())?,
        _ => bail!("Unknown address record format"),
    };
    let mut output = BufWriter::new(File::create(&args[2])?);
    for (address, data) in records {
        output.write_all(&address.to_be_bytes())?;
        output.write_all(&(data.len() as u32).to_be_bytes())?;
        output.write_all(&data)?;
    }
    output.flush()?;
    Ok(())
}
fn decode_intel_hex_lines<'a, I>(lines: I) -> Result<Vec<(u32, Vec<u8>)>>
where
    I: Iterator<Item = &'a str>,
{
    let mut base: u32 = 0;
    let mut eof = false;
    let mut dos_end = false;
    let mut segments: Vec<(u32, Vec<u8>)> = Vec::new();

    for (line_no, raw) in lines.enumerate() {
        let line = raw.trim();
        if line.is_empty() {
            continue;
        }
        if eof {
            if line == "\u{001a}" && !dos_end {
                dos_end = true;
                continue;
            }
            bail!(
                "Intel HEX: data after the end-of-file record at line {}",
                line_no + 1
            );
        }
        if line.starts_with(';') {
            continue;
        }
        if !line.starts_with(':') {
            bail!("Intel HEX: invalid line {} (missing ':')", line_no + 1);
        }
        let bytes = hex_to_bytes(&line[1..])
            .with_context(|| format!("Intel HEX: bad hex at line {}", line_no + 1))?;
        if bytes.len() < 5 {
            bail!("Intel HEX: short line {}", line_no + 1);
        }
        let len = bytes[0] as usize;
        if bytes.len() != len + 5 {
            bail!("Intel HEX: length mismatch at line {}", line_no + 1);
        }
        let addr = ((bytes[1] as u16) << 8 | bytes[2] as u16) as u32;
        let rectype = bytes[3];
        let data = &bytes[4..4 + len];
        let checksum = bytes[4 + len];

        let mut sum: u8 = 0;
        for &b in &bytes[..4 + len] {
            sum = sum.wrapping_add(b);
        }
        sum = sum.wrapping_add(checksum);
        if sum != 0 {
            bail!("Intel HEX: checksum mismatch at line {}", line_no + 1);
        }

        match rectype {
            0x00 => {
                let addr = base
                    .checked_add(addr)
                    .context("HEX address exceeds 32 bits")?;
                if len > 0 {
                    addr.checked_add(len as u32 - 1)
                        .context("HEX address exceeds 32 bits")?;
                    segments.push((addr, data.to_vec()));
                }
            }
            0x01 => {
                if len != 0 || addr != 0 {
                    bail!(
                        "Intel HEX: malformed end-of-file record at line {}",
                        line_no + 1
                    );
                }
                eof = true;
            }
            0x02 => {
                if data.len() != 2 || addr != 0 {
                    bail!("Intel HEX: bad ext segment record at line {}", line_no + 1);
                }
                let seg = ((data[0] as u32) << 8) | data[1] as u32;
                base = seg << 4;
            }
            0x04 => {
                if data.len() != 2 || addr != 0 {
                    bail!("Intel HEX: bad ext linear record at line {}", line_no + 1);
                }
                let upper = ((data[0] as u32) << 8) | data[1] as u32;
                base = upper << 16;
            }
            0x03 | 0x05 => {
                if data.len() != 4 || addr != 0 {
                    bail!("Intel HEX: malformed start address at line {}", line_no + 1);
                }
            }
            _ => {
                bail!(
                    "Intel HEX: unsupported record type {:02X} at line {}",
                    rectype,
                    line_no + 1
                );
            }
        }
    }

    if !eof {
        bail!("Intel HEX: missing end-of-file record");
    }
    if segments.is_empty() {
        bail!("No data records found");
    }
    Ok(segments)
}

fn decode_srec_lines<'a, I>(lines: I) -> Result<Vec<(u32, Vec<u8>)>>
where
    I: Iterator<Item = &'a str>,
{
    let mut segments: Vec<(u32, Vec<u8>)> = Vec::new();

    for (line_no, raw) in lines.enumerate() {
        let line = raw.trim();
        if line.is_empty() {
            continue;
        }
        if !line.starts_with('S') || line.len() < 4 {
            bail!("S-Record: invalid line {}", line_no + 1);
        }
        let rectype = line.as_bytes()[1];
        let bytes = hex_to_bytes(&line[2..])
            .with_context(|| format!("S-Record: bad hex at line {}", line_no + 1))?;
        if bytes.is_empty() {
            bail!("S-Record: short line {}", line_no + 1);
        }
        let count = bytes[0] as usize;
        if bytes.len() != count + 1 {
            bail!("S-Record: length mismatch at line {}", line_no + 1);
        }

        let addr_len = match rectype {
            b'0' | b'1' | b'5' | b'9' => 2,
            b'2' | b'6' | b'8' => 3,
            b'3' | b'7' => 4,
            _ => bail!(
                "S-Record: unsupported record type {} at line {}",
                rectype as char,
                line_no + 1
            ),
        };
        if 1 + addr_len >= bytes.len() {
            bail!("S-Record: short address at line {}", line_no + 1);
        }
        let mut addr: u32 = 0;
        for &b in &bytes[1..1 + addr_len] {
            addr = (addr << 8) | b as u32;
        }
        let data = &bytes[1 + addr_len..bytes.len() - 1];
        let checksum = bytes[bytes.len() - 1];

        let mut sum: u8 = 0;
        for &b in &bytes[..bytes.len() - 1] {
            sum = sum.wrapping_add(b);
        }
        sum = sum.wrapping_add(checksum);
        if sum != 0xFF {
            bail!("S-Record: checksum mismatch at line {}", line_no + 1);
        }

        match rectype {
            b'1' | b'2' | b'3' => {
                if !data.is_empty() {
                    addr.checked_add(data.len() as u32 - 1)
                        .context("S-record address exceeds 32 bits")?;
                    segments.push((addr, data.to_vec()));
                }
            }
            _ => {}
        }
    }

    if segments.is_empty() {
        bail!("No data records found");
    }
    Ok(segments)
}
fn hex_to_bytes(s: &str) -> Result<Vec<u8>> {
    let s = s.trim();
    if s.len() % 2 != 0 {
        bail!("odd-length hex string");
    }
    let mut out = Vec::with_capacity(s.len() / 2);
    let bytes = s.as_bytes();
    let mut i = 0usize;
    while i < bytes.len() {
        let hi = from_hex_digit(bytes[i])?;
        let lo = from_hex_digit(bytes[i + 1])?;
        out.push((hi << 4) | lo);
        i += 2;
    }
    Ok(out)
}

fn from_hex_digit(b: u8) -> Result<u8> {
    match b {
        b'0'..=b'9' => Ok(b - b'0'),
        b'a'..=b'f' => Ok(b - b'a' + 10),
        b'A'..=b'F' => Ok(b - b'A' + 10),
        _ => bail!("invalid hex digit"),
    }
}
