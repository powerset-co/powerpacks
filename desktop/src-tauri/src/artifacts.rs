//! Scoped local artifact resolution, Save As copy, and Finder reveal for the desktop chat viewer.
//!
//! Mirrors `packs/shared/web/artifacts.py`: only regular files strictly inside
//! `<app_root>/.powerpacks/` with allowlisted document/data extensions and no sensitive
//! directory or filename fragments are accepted.

use std::fs;
use std::path::{Component, Path, PathBuf};

const ALLOWED_EXTS: &[&str] = &[
    "csv", "tsv", "xlsx", "md", "markdown", "json", "jsonl", "txt", "yaml", "yml", "log",
];

const BLOCKED_DIR_PARTS: &[&str] = &[
    "codex-home",
    "auth",
    "tokens",
    "credentials",
    "cookies",
    "secrets",
];

const BLOCKED_FILENAME_FRAGMENTS: &[&str] = &[
    "credential",
    "secret",
    "token",
    "cookie",
    "auth",
    ".env",
    "apikey",
    "api_key",
    "api-key",
    "password",
];

fn clean_raw_path(raw: &str) -> String {
    let mut s = raw.trim();
    if let Some(rest) = s.strip_prefix("file://") {
        s = rest;
    }
    if let Some((before_hash, _)) = s.split_once('#') {
        s = before_hash;
    }
    s.trim().to_string()
}

/// Validates and resolves `raw` strictly inside `<root>/.powerpacks/`.
pub fn resolve_artifact(root: &Path, raw: &str) -> Result<PathBuf, String> {
    let cleaned = clean_raw_path(raw);
    if cleaned.is_empty() || cleaned.contains('\0') {
        return Err("Missing or invalid artifact path.".into());
    }
    let root_canon = root
        .canonicalize()
        .map_err(|e| format!("Could not resolve Powerpacks root: {e}"))?;
    let allowed_root = root_canon.join(".powerpacks");
    let allowed_canon = allowed_root
        .canonicalize()
        .map_err(|_| "No .powerpacks folder exists yet.".to_string())?;

    let cand = PathBuf::from(&cleaned);
    let joined = if cand.is_absolute() {
        cand
    } else {
        root_canon.join(cand)
    };
    let resolved = joined
        .canonicalize()
        .map_err(|_| "Artifact file not found.".to_string())?;

    let rel = resolved
        .strip_prefix(&allowed_canon)
        .map_err(|_| "Artifact path must be inside .powerpacks/.".to_string())?;

    if !resolved.is_file() {
        return Err("Artifact path is not a file.".into());
    }

    for comp in rel.components() {
        if let Component::Normal(seg) = comp {
            let low = seg.to_string_lossy().to_lowercase();
            if BLOCKED_DIR_PARTS.contains(&low.as_str()) {
                return Err("Access to protected directory denied.".into());
            }
        }
    }

    let fname_low = resolved
        .file_name()
        .map(|n| n.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    if BLOCKED_FILENAME_FRAGMENTS
        .iter()
        .any(|frag| fname_low.contains(frag))
    {
        return Err("Access to protected file denied.".into());
    }

    let ext = resolved
        .extension()
        .map(|e| e.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    if !ALLOWED_EXTS.contains(&ext.as_str()) {
        return Err(format!("Unsupported artifact file type: .{ext}"));
    }

    Ok(resolved)
}

/// Picks a non-colliding path inside `dir` (e.g. `report.csv`, `report (2).csv`).
pub fn unique_download_path(dir: &Path, filename: &str) -> PathBuf {
    let safe_name = Path::new(filename)
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .filter(|n| !n.is_empty())
        .unwrap_or_else(|| "download".into());
    let first = dir.join(&safe_name);
    if !first.exists() {
        return first;
    }
    let p = Path::new(&safe_name);
    let stem = p
        .file_stem()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| safe_name.clone());
    let ext = p.extension().map(|e| e.to_string_lossy().to_string());
    for n in 2..10_000u32 {
        let cand_name = match &ext {
            Some(e) if !e.is_empty() => format!("{stem} ({n}).{e}"),
            _ => format!("{stem} ({n})"),
        };
        let cand = dir.join(cand_name);
        if !cand.exists() {
            return cand;
        }
    }
    first
}

/// Copies a validated artifact to `dest`.
pub fn copy_artifact(root: &Path, raw: &str, dest: &Path) -> Result<PathBuf, String> {
    let src = resolve_artifact(root, raw)?;
    if let Some(parent) = dest.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("Could not create folder: {e}"))?;
    }
    fs::copy(&src, dest).map_err(|e| format!("Could not save file: {e}"))?;
    Ok(dest.to_path_buf())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_root(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "powerpacks-artifacts-test-{tag}-{}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(dir.join(".powerpacks/exports/lps")).unwrap();
        dir
    }

    #[test]
    fn resolves_and_copies_allowed_artifacts_and_deduplicates_names() {
        let root = temp_root("copy");
        let csv_path = root.join(".powerpacks/exports/lps/outreach.csv");
        fs::write(&csv_path, "Group,Emails\nOak,5\n").unwrap();

        let dest_dir = root.join("downloads");
        fs::create_dir_all(&dest_dir).unwrap();
        let first = unique_download_path(&dest_dir, "outreach.csv");
        copy_artifact(&root, ".powerpacks/exports/lps/outreach.csv", &first).unwrap();
        assert_eq!(fs::read_to_string(&first).unwrap(), "Group,Emails\nOak,5\n");

        let second = unique_download_path(&dest_dir, "outreach.csv");
        assert!(second.ends_with("outreach (2).csv"));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn rejects_traversal_and_sensitive_files() {
        let root = temp_root("block");
        fs::write(root.join(".env"), "OPENAI_API_KEY=secret").unwrap();
        fs::write(root.join(".powerpacks/credentials.json"), "{}").unwrap();
        fs::create_dir_all(root.join(".powerpacks/codex-home")).unwrap();
        fs::write(root.join(".powerpacks/codex-home/auth.json"), "{}").unwrap();
        fs::write(root.join(".powerpacks/deep.sqlite"), "db").unwrap();

        for bad in [
            ".env",
            ".powerpacks/../.env",
            ".powerpacks/credentials.json",
            ".powerpacks/codex-home/auth.json",
            ".powerpacks/deep.sqlite",
        ] {
            assert!(resolve_artifact(&root, bad).is_err(), "should reject {bad}");
        }
        let _ = fs::remove_dir_all(&root);
    }
}
