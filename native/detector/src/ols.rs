use anyhow::{bail, Result};
use std::collections::BTreeMap;

const MAGIC_TEXT: &str = "WinOLS File";
const NULL_LEN: u32 = 0xFFFF_FFFF;
const U32_SIZE: usize = 4;
const HEADER_SCAN: usize = 64 * 1024;
pub(super) const MAX_OLS_SIZE: usize = 256 * 1024 * 1024;
const MIN_IMAGE_SIZE: usize = 0x400;
const MAX_RECORD_LEN: usize = 4096;
const MAX_SCAN_RECORD_LEN: usize = 256;
// Vehicle block ends with a 0xFFFFFFFE separator; ECU properties follow it.
const ECU_BLOCK_SEPARATOR: u32 = 0xFFFF_FFFE;
const METADATA_FIELDS: [&str; 16] = [
    "brand",
    "model",
    "vehicle_type",
    "year",
    "fuel",
    "displacement",
    "power",
    "transmission",
    "ecu_brand",
    "ecu_model",
    "hw",
    "sw",
    "sw_number",
    "sw_version",
    "vin",
    "project",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OlsKind {
    Firmware,
    Project,
    NotOls,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OlsFirmware {
    pub version_labels: Vec<String>,
    pub images: Vec<Vec<u8>>,
    pub metadata: BTreeMap<String, String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum RecordKind {
    Str,
    Empty,
    Null,
}

#[derive(Debug, Clone)]
struct Record {
    value: Option<String>,
    next: usize,
    kind: RecordKind,
}

#[derive(Debug, Clone)]
struct OlsHeader {
    metadata: BTreeMap<String, String>,
    pool_after: Vec<String>,
    filename: String,
    ols_version: String,
    versions: String,
    expected_num_images: Option<usize>,
}

#[derive(Debug, Clone, Copy)]
struct ImageLayout {
    image_size: usize,
    num_images: usize,
    image_offset: usize,
}

pub fn detect_ols(bytes: &[u8]) -> OlsKind {
    if bytes.len() > MAX_OLS_SIZE {
        return OlsKind::NotOls;
    }

    let Ok(Some(header)) = read_header(bytes) else {
        return OlsKind::NotOls;
    };

    match resolve_image(bytes, &header) {
        Ok(Some(_)) => OlsKind::Firmware,
        Ok(None) => OlsKind::Project,
        Err(_) => OlsKind::Firmware,
    }
}

pub fn extract_ols_images(bytes: &[u8]) -> Result<OlsFirmware> {
    if bytes.len() > MAX_OLS_SIZE {
        bail!(
            "WinOLS file too large: {} bytes (max {})",
            bytes.len(),
            MAX_OLS_SIZE
        );
    }

    let header = read_header(bytes)?
        .ok_or_else(|| anyhow::anyhow!("not a WinOLS file: missing {MAGIC_TEXT:?} magic"))?;
    let layout = resolve_image(bytes, &header)?
        .ok_or_else(|| anyhow::anyhow!("WinOLS project has no firmware image"))?;
    if layout.num_images == 0 {
        bail!("WinOLS image count is zero");
    }

    let end = layout
        .image_offset
        .checked_add(layout.image_size.saturating_mul(layout.num_images))
        .ok_or_else(|| anyhow::anyhow!("WinOLS image range overflow"))?;
    if end > bytes.len() {
        bail!("WinOLS image range exceeds file size");
    }

    let mut images = Vec::with_capacity(layout.num_images);
    for index in 0..layout.num_images {
        let start = layout
            .image_offset
            .checked_add(index.saturating_mul(layout.image_size))
            .ok_or_else(|| anyhow::anyhow!("WinOLS image offset overflow"))?;
        let end = start
            .checked_add(layout.image_size)
            .ok_or_else(|| anyhow::anyhow!("WinOLS image end overflow"))?;
        if end > bytes.len() {
            bail!("WinOLS image {index} exceeds file size");
        }
        images.push(bytes[start..end].to_vec());
    }

    let mut metadata = header.metadata;
    metadata.insert("image_offset".to_string(), layout.image_offset.to_string());
    metadata.insert("image_size".to_string(), layout.image_size.to_string());
    metadata.insert("num_images".to_string(), layout.num_images.to_string());
    if !header.filename.is_empty() {
        metadata.insert("filename".to_string(), header.filename);
    }
    if !header.ols_version.is_empty() {
        metadata.insert("ols_version".to_string(), header.ols_version);
    }
    if !header.versions.is_empty() {
        metadata.insert("versions".to_string(), header.versions.clone());
    }

    Ok(OlsFirmware {
        version_labels: version_labels(&header.versions, layout.num_images),
        images,
        metadata,
    })
}

pub fn default_version_index(labels: &[String]) -> usize {
    labels
        .iter()
        .position(|label| label.trim().eq_ignore_ascii_case("Original"))
        .unwrap_or(0)
}

/// Read the project-properties area list only for an exact embedded firmware image.
pub fn project_data_areas(bytes: &[u8], image: &[u8]) -> Option<Vec<(u32, u32)>> {
    let header = read_header(bytes).ok()??;
    let layout = resolve_image(bytes, &header).ok()??;
    if image.is_empty()
        || layout.image_size != image.len()
        || !bytes
            .get(layout.image_offset..)?
            .chunks_exact(layout.image_size)
            .any(|chunk| chunk == image)
    {
        return None;
    }
    let head = bytes.get(..layout.image_offset.min(HEADER_SCAN))?;
    // The properties block holds a counted range list, checksum summary and three
    // text properties, followed by the binary image size and format marker.
    // This prevents range-shaped content in project names or comments from matching.
    for (pos, _) in head.windows(2).enumerate().filter(|(_, s)| *s == b": ") {
        let digits = head[..pos]
            .iter()
            .rev()
            .take_while(|c| c.is_ascii_digit())
            .count();
        if digits == 0 || digits > 4 || pos < digits + 4 {
            continue;
        }
        let Some(field) = read_record(head, pos - digits - 4, MAX_RECORD_LEN)
            .ok()
            .flatten()
        else {
            continue;
        };
        let Some(value) = field.value else { continue };
        let Some((count, payload)) = value.split_once(": ") else {
            continue;
        };
        let Ok(count) = count.parse::<usize>() else {
            continue;
        };
        if count == 0 || !matches_area_properties(head, field.next, layout.image_size) {
            continue;
        }
        let areas: Option<Vec<_>> = payload
            .split(',')
            .map(|range| {
                let (a, b) = range.trim().split_once('-')?;
                if [a, b].iter().any(|s| {
                    s.len() > 8 || s.is_empty() || !s.bytes().all(|c| c.is_ascii_hexdigit())
                }) {
                    return None;
                }
                let first = u32::from_str_radix(a, 16).ok()?;
                let end = u32::from_str_radix(b, 16).ok()?.checked_add(1)?;
                (first < end && end as usize <= image.len()).then_some((first, end))
            })
            .collect();
        if let Some(mut ranges) = areas {
            ranges.sort_unstable();
            if ranges.len() == count && ranges.windows(2).all(|p| p[0].1 <= p[1].0) {
                return Some(ranges);
            }
        }
    }
    None
}

fn matches_area_properties(head: &[u8], offset: usize, image_size: usize) -> bool {
    let Some(summary) = read_record(head, offset, MAX_RECORD_LEN).ok().flatten() else {
        return false;
    };
    let Some(text) = summary.value else {
        return false;
    };
    let Some((count, entries)) = text.split_once(" (") else {
        return false;
    };
    if count.parse::<usize>().is_err() || !entries.ends_with(')') {
        return false;
    }
    let mut pos = summary.next;
    for _ in 0..3 {
        let Some(field) = read_record(head, pos, MAX_RECORD_LEN).ok().flatten() else {
            return false;
        };
        pos = field.next;
    }
    u32_from_le(head, pos).ok().map(|n| n as usize) == Some(image_size)
        && u32_from_le(head, pos + 4).ok() == Some(4)
}

fn read_header(bytes: &[u8]) -> Result<Option<OlsHeader>> {
    let scan_len = bytes.len().min(HEADER_SCAN);
    let head = &bytes[..scan_len];
    let Some(first) = read_record(head, 0, MAX_RECORD_LEN)? else {
        return Ok(None);
    };
    if first.kind != RecordKind::Str || first.value.as_deref() != Some(MAGIC_TEXT) {
        return Ok(None);
    }

    if bytes.len() >= 0x18 {
        let declared = u32_from_le(bytes, 0x14)? as usize;
        if declared != 0 && declared != bytes.len() {
            bail!(
                "WinOLS declared file size {} does not match actual {}",
                declared,
                bytes.len()
            );
        }
    }

    let (vehicle, vehicle_end) = scan_strings(head, 0x18, scan_len)?;
    let vehicle_fields = vehicle
        .iter()
        .map(|record| record.value.clone())
        .collect::<Vec<_>>();
    let mut ecu_fields: Vec<Option<String>> = Vec::new();
    if vehicle_end + U32_SIZE <= scan_len && u32_from_le(head, vehicle_end)? == ECU_BLOCK_SEPARATOR
    {
        let (ecu, _) = scan_strings(head, vehicle_end + U32_SIZE, scan_len)?;
        ecu_fields = ecu.iter().map(|record| record.value.clone()).collect();
    }
    let mut metadata = metadata_from_property_blocks(&vehicle_fields, &ecu_fields);
    let pool_after = collect_all_strings(head, vehicle_end, scan_len, 2, MAX_SCAN_RECORD_LEN)?;
    let all_strings = collect_all_strings(head, 0x18, scan_len, 2, MAX_SCAN_RECORD_LEN)?;
    if let Some(vin) = all_strings.iter().find(|s| looks_like_vin(s)) {
        metadata.insert("vin".to_string(), vin.clone());
    }
    let filename = all_strings
        .iter()
        .find(|s| {
            let lower = s.to_ascii_lowercase();
            lower.ends_with(".ols") || lower.ends_with(".kp")
        })
        .cloned()
        .unwrap_or_default();
    let ols_version = all_strings
        .iter()
        .find(|s| s.starts_with("OLS "))
        .cloned()
        .unwrap_or_default();
    let versions = all_strings
        .iter()
        .find(|s| version_count_from_string(s).is_some() && s.contains("Original"))
        .or_else(|| {
            all_strings
                .iter()
                .find(|s| version_count_from_string(s).is_some())
        })
        .cloned()
        .unwrap_or_default();
    let expected_num_images = version_count_from_string(&versions);

    Ok(Some(OlsHeader {
        metadata,
        pool_after,
        filename,
        ols_version,
        versions,
        expected_num_images,
    }))
}

fn read_record(buf: &[u8], offset: usize, max_len: usize) -> Result<Option<Record>> {
    if offset
        .checked_add(U32_SIZE)
        .map_or(true, |end| end > buf.len())
    {
        return Ok(None);
    }
    let n = u32_from_le(buf, offset)?;
    if n == NULL_LEN {
        return Ok(Some(Record {
            value: None,
            next: offset + U32_SIZE,
            kind: RecordKind::Null,
        }));
    }
    if n == 0 {
        return Ok(Some(Record {
            value: Some(String::new()),
            next: offset + U32_SIZE,
            kind: RecordKind::Empty,
        }));
    }

    let len = n as usize;
    if len > max_len {
        return Ok(None);
    }
    let start = offset + U32_SIZE;
    let end = match start.checked_add(len) {
        Some(end) if end <= buf.len() => end,
        _ => return Ok(None),
    };
    let payload = &buf[start..end];
    if !looks_like_latin1_text(payload) {
        return Ok(None);
    }
    Ok(Some(Record {
        value: Some(latin1_to_string(payload)),
        next: end,
        kind: RecordKind::Str,
    }))
}

fn scan_strings(buf: &[u8], start: usize, limit: usize) -> Result<(Vec<Record>, usize)> {
    let mut out = Vec::new();
    let mut offset = start;
    let end = buf.len().min(limit);
    while offset < end {
        let Some(record) = read_record(buf, offset, MAX_RECORD_LEN)? else {
            break;
        };
        offset = record.next;
        out.push(record);
    }
    Ok((out, offset))
}

fn collect_all_strings(
    buf: &[u8],
    start: usize,
    limit: usize,
    min_len: usize,
    max_len: usize,
) -> Result<Vec<String>> {
    let mut out = Vec::new();
    let mut offset = start;
    let end = buf.len().min(limit);
    while offset < end {
        match read_record(buf, offset, max_len)? {
            Some(record)
                if record.kind == RecordKind::Str
                    && record
                        .value
                        .as_ref()
                        .map_or(false, |value| value.len() >= min_len) =>
            {
                if let Some(value) = record.value {
                    out.push(value);
                }
                offset = record.next;
            }
            _ => offset += 1,
        }
    }
    Ok(out)
}

// Property blocks use a fixed field order (verified against real WinOLS 5.0 projects):
// vehicle: [producer, model, type, build year, fuel, displacement, power, transmission]
// ecu:     [producer, build, hardware number, software number, software version, client]
fn metadata_from_property_blocks(
    vehicle: &[Option<String>],
    ecu: &[Option<String>],
) -> BTreeMap<String, String> {
    let mut metadata = METADATA_FIELDS
        .iter()
        .map(|key| ((*key).to_string(), String::new()))
        .collect::<BTreeMap<_, _>>();

    let field = |fields: &[Option<String>], idx: usize| -> String {
        fields
            .get(idx)
            .and_then(|value| value.as_deref())
            .unwrap_or_default()
            .trim()
            .to_string()
    };

    for (idx, key) in [
        "brand",
        "model",
        "vehicle_type",
        "year",
        "fuel",
        "displacement",
        "power",
        "transmission",
    ]
    .iter()
    .enumerate()
    {
        metadata.insert((*key).to_string(), field(vehicle, idx));
    }

    metadata.insert("ecu_brand".to_string(), field(ecu, 0));
    metadata.insert("ecu_model".to_string(), field(ecu, 1));
    metadata.insert("hw".to_string(), field(ecu, 2));
    metadata.insert("sw_number".to_string(), field(ecu, 3));
    metadata.insert("sw_version".to_string(), field(ecu, 4));
    let sw = match field(ecu, 4) {
        value if !value.is_empty() => value,
        _ => field(ecu, 3),
    };
    metadata.insert("sw".to_string(), sw);

    metadata
}

fn looks_like_vin(s: &str) -> bool {
    s.len() == 17
        && s.bytes()
            .all(|b| matches!(b, b'A'..=b'Z' | b'0'..=b'9') && !matches!(b, b'I' | b'O' | b'Q'))
        && s.bytes().any(|b| b.is_ascii_digit())
        && s.bytes().any(|b| b.is_ascii_uppercase())
}

fn resolve_image(bytes: &[u8], header: &OlsHeader) -> Result<Option<ImageLayout>> {
    let filesize = bytes.len();
    let candidates =
        image_size_candidates(&header.pool_after, filesize, header.expected_num_images);
    if candidates.is_empty() {
        return Ok(None);
    }

    if let Some(expected_num) = header.expected_num_images {
        if expected_num == 0 {
            bail!("WinOLS version string declares zero images");
        }

        let mut matching = Vec::new();
        let mut invalid_offsets = Vec::new();
        for (size, _) in &candidates {
            let Some(total_images_size) = size.checked_mul(expected_num) else {
                invalid_offsets.push(*size);
                continue;
            };
            if total_images_size >= filesize {
                invalid_offsets.push(*size);
                continue;
            }
            // Duzy zaimportowany DAMOS bywa wiekszy niz jeden obraz flasha, wiec
            // region naglowka (offset) moze legalnie przekraczac image_size —
            // gorna granica odrzucalaby prawidlowy rozmiar (np. Audi ME7/BMW MEVD17
            // z pelnym mappackiem). O wyborze decyduje ranking ponizej.
            let offset = filesize - total_images_size;
            if offset == 0 {
                invalid_offsets.push(*size);
                continue;
            }
            let layout = ImageLayout {
                image_size: *size,
                num_images: expected_num,
                image_offset: offset,
            };
            // Layout spoza starej granicy (offset >= image_size) akceptujemy tylko
            // potwierdzony trescia (wspolny naglowek wszystkich wersji) — inaczej
            // przypadkowy token dawalby fail-open tam, gdzie kod wczesniej
            // bezpiecznie odrzucal caly plik.
            if offset >= *size && !image_starts_identical(bytes, &layout) {
                invalid_offsets.push(*size);
                continue;
            }
            matching.push(layout);
        }
        if matching.is_empty() {
            if invalid_offsets.is_empty() {
                return Ok(None);
            }
            bail!("WinOLS image_size candidates do not fit declared version count");
        }
        // Realny rozmiar flasha poznajemy po identycznym poczatku wszystkich wersji
        // (wspolny naglowek ECU) i wyrownaniu do 64KB; przypadkowy token hex z puli
        // deskryptorow zwykle nie spelnia zadnego z tych warunkow.
        matching.sort_by_key(|layout| {
            (
                image_starts_identical(bytes, layout),
                layout.image_size % 0x1_0000 == 0,
                layout.image_size,
            )
        });
        return Ok(matching.pop());
    }

    if candidates.len() > 1 {
        let sizes = candidates
            .iter()
            .map(|(size, num)| format!("0x{size:X}/{num}"))
            .collect::<Vec<_>>()
            .join(", ");
        bail!("ambiguous WinOLS image_size candidates without version string: {sizes}");
    }

    let (image_size, num_images) = candidates[0];
    if num_images == 0 {
        bail!("WinOLS image count is zero");
    }
    let total_images_size = image_size
        .checked_mul(num_images)
        .ok_or_else(|| anyhow::anyhow!("WinOLS image range overflow"))?;
    if total_images_size >= filesize {
        bail!("WinOLS image offset is not positive");
    }
    let image_offset = filesize - total_images_size;
    if image_offset == 0 {
        bail!("WinOLS image offset is outside header range");
    }
    Ok(Some(ImageLayout {
        image_size,
        num_images,
        image_offset,
    }))
}

/// Wersje flasha w projekcie WinOLS zaczynaja sie tym samym naglowkiem ECU;
/// rozjazd na pierwszych bajtach oznacza, ze granice obrazow trafily w deskryptory.
fn image_starts_identical(bytes: &[u8], layout: &ImageLayout) -> bool {
    let probe = 64usize.min(layout.image_size);
    let Some(first) = bytes.get(layout.image_offset..layout.image_offset + probe) else {
        return false;
    };
    (1..layout.num_images).all(|index| {
        let start = layout.image_offset + index * layout.image_size;
        bytes
            .get(start..start + probe)
            .is_some_and(|slice| slice == first)
    })
}

fn image_size_candidates(
    strings: &[String],
    filesize: usize,
    expected_num_images: Option<usize>,
) -> Vec<(usize, usize)> {
    let mut candidates = Vec::new();
    for value in strings {
        if !is_hex_token(value) {
            continue;
        }
        let Ok(size) = usize::from_str_radix(value, 16) else {
            continue;
        };
        if size < MIN_IMAGE_SIZE {
            continue;
        }

        if let Some(expected_num) = expected_num_images {
            if expected_num == 0 {
                continue;
            }
            if size
                .checked_mul(expected_num)
                .map_or(false, |total| total < filesize)
            {
                candidates.push((size, expected_num));
            }
            continue;
        }

        let num = filesize / size;
        let total = size.saturating_mul(num);
        let header_size = filesize.saturating_sub(total);
        if (1..=32).contains(&num) && header_size > 0 && header_size < size {
            candidates.push((size, num));
        }
    }
    candidates.sort_unstable();
    candidates.dedup();
    candidates
}

fn version_count_from_string(value: &str) -> Option<usize> {
    let trimmed = value.trim_start();
    let digits_len = trimmed.bytes().take_while(|b| b.is_ascii_digit()).count();
    if digits_len == 0 || !trimmed[digits_len..].trim_start().starts_with('(') {
        return None;
    }
    let extra_versions = trimmed[..digits_len].parse::<usize>().ok()?;
    extra_versions.checked_add(1)
}

fn version_labels(raw: &str, num_images: usize) -> Vec<String> {
    let mut labels = Vec::new();
    if let (Some(start), Some(end)) = (raw.find('('), raw.rfind(')')) {
        if end > start {
            for item in raw[start + 1..end].split(',') {
                let label = item
                    .split(':')
                    .next()
                    .map(str::trim)
                    .unwrap_or_default()
                    .to_string();
                if !label.is_empty() {
                    labels.push(label);
                }
            }
        }
    }
    while labels.len() < num_images {
        labels.push(format!("v{}", labels.len()));
    }
    labels.truncate(num_images);
    labels
}

fn is_hex_token(value: &str) -> bool {
    let len = value.len();
    (3..=8).contains(&len) && value.bytes().all(|b| b.is_ascii_hexdigit())
}

fn looks_like_latin1_text(payload: &[u8]) -> bool {
    let printable = payload
        .iter()
        .filter(|b| matches!(b, 0x09 | 0x20..=0x7E | 0xA0..=0xFF))
        .count();
    printable >= payload.len().max(1) * 7 / 10
}

fn latin1_to_string(payload: &[u8]) -> String {
    payload.iter().map(|b| char::from(*b)).collect()
}

fn u32_from_le(buf: &[u8], offset: usize) -> Result<u32> {
    let end = offset
        .checked_add(U32_SIZE)
        .ok_or_else(|| anyhow::anyhow!("offset overflow"))?;
    if end > buf.len() {
        bail!("truncated u32 at offset {offset}");
    }
    Ok(u32::from_le_bytes([
        buf[offset],
        buf[offset + 1],
        buf[offset + 2],
        buf[offset + 3],
    ]))
}
