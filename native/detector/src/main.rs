mod axis_pool;
mod counted;
mod data_areas;
mod definitions_cli;
mod map_detect;
mod map_detect_v2;
mod map_grid;
mod map_profiles;
mod word_counts;

use std::error::Error;
use std::io::{self, Read};

fn main() -> Result<(), Box<dyn Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("definitions") {
        return definitions_cli::run(&args[1..]);
    }
    if args.first().map(String::as_str) == Some("data-areas") && args.len() <= 2 {
        let mut image = Vec::new();
        io::stdin().read_to_end(&mut image)?;
        if let Some(project) = args.get(1) {
            if let Some(ranges) = definitions_cli::ols_data_areas(project.as_ref(), &image)? {
                serde_json::to_writer(
                    io::stdout().lock(),
                    &serde_json::json!({"source":"ols", "ranges":ranges}),
                )?;
                return Ok(());
            }
        }
        let mut regions = data_areas::detect(&image);
        regions.sort_unstable_by_key(|&(first, _)| first);
        let ranges: Vec<_> = regions
            .into_iter()
            .map(|(first, last)| (first, last + 1))
            .collect();
        serde_json::to_writer(
            io::stdout().lock(),
            &serde_json::json!({"source":"inferred", "ranges":ranges}),
        )?;
        return Ok(());
    }
    if args.first().map(String::as_str) != Some("detect") || !matches!(args.len(), 1 | 3 | 4) {
        return Err(
            "Usage: tunersbay-engine detect [start end-exclusive [auto|generic|bosch]] < image.bin"
                .into(),
        );
    }
    let mut image = Vec::new();
    io::stdin().read_to_end(&mut image)?;
    let image_end =
        u32::try_from(image.len()).map_err(|_| "Image exceeds the detector address range")?;
    let (start, end) = if args.len() >= 3 {
        (args[1].parse::<u32>()?, args[2].parse::<u32>()?)
    } else {
        (0, image_end)
    };
    if end > image_end || start > end {
        return Err("Search range is outside the image".into());
    }
    let mode = args.get(3).map(String::as_str).unwrap_or("auto");
    match mode {
        "bosch" => {
            let candidates = counted::detect(&image, start as usize, end as usize);
            serde_json::to_writer(io::stdout().lock(), &candidates)?;
            return Ok(());
        }
        "auto" | "generic" => (),
        _ => return Err("Unknown map search layout".into()),
    }
    let mut structural = Vec::new();
    let mut established_format = false;
    if mode == "auto" {
        let word_maps = word_counts::detect(&image, start as usize, end as usize);
        let byte_maps = counted::detect(&image, start as usize, end as usize);
        // A family of adjacent, complete records corroborates its own layout.
        // Isolated accidental headers in a different encoding receive no such
        // priority. Without an established layout the ordinary full scan runs.
        let words_established = recurring_boundaries(&word_maps);
        let bytes_established = recurring_boundaries(&byte_maps);
        established_format = words_established || bytes_established;
        if words_established || !established_format {
            structural = word_maps;
        }
        if bytes_established || !established_format {
            map_detect_v2::append_candidates_nms(&mut structural, byte_maps);
        }
    }
    // Both generic scanners decode aligned 16-bit axes. Keep the alignment relative to
    // the file when the requested region begins in the middle of a word.
    let areas = [(start.saturating_add(start % 2).min(end), end)];
    let mut candidates = map_detect_v2::detect_map_candidates_v2(&image, &areas, None, 8);
    if established_format {
        // Keep independently strong contiguous-axis tables from other sections
        // of a mixed image. Conventional shape guesses rank below real headers.
        candidates
            .retain(|c| c.score >= 0.90 && c.layout_variant.as_deref() == Some("axis_pair_v2"));
    } else {
        let conventional = map_detect::detect_map_candidates(&image, &areas, None, 8);
        map_detect_v2::append_candidates_nms(&mut candidates, conventional);
    }
    map_detect_v2::append_candidates_nms(&mut structural, candidates);
    if mode == "auto" {
        let aligned_start = (start as usize).next_multiple_of(4096).min(end as usize);
        let regions: Vec<_> = data_areas::detect(&image[aligned_start..end as usize])
            .into_iter()
            .map(|(first, last)| (first + aligned_start as u32, last + aligned_start as u32))
            .collect();
        for map in &mut structural {
            map.search_area = regions
                .iter()
                .copied()
                .find(|&(first, last)| map.start >= first && map.end <= last);
        }
    }
    serde_json::to_writer(io::stdout().lock(), &structural)?;
    Ok(())
}

fn recurring_boundaries(maps: &[map_detect::InspectMapCandidate]) -> bool {
    use std::collections::BTreeSet;
    let starts: BTreeSet<_> = maps.iter().map(|m| m.start).collect();
    maps.iter()
        .filter(|m| starts.contains(&m.end.saturating_add(1)))
        .take(3)
        .count()
        >= 3
}
