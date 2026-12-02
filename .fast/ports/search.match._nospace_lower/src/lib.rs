//! Rust port of search.match._nospace_lower (scripts/search/match.py:17).

use pyo3::prelude::*;

// Same measured set as the sibling ports (scripts/search/lang.py NOSPACE_CODEPOINTS).
const NOSPACE: &[u32] = &[
    9, 10, 11, 12, 13, 28, 29, 30, 31, 32, 133, 160, 5760, 8192, 8193, 8194, 8195, 8196,
    8197, 8198, 8199, 8200, 8201, 8202, 8232, 8233, 8239, 8287, 12288,
];

#[inline]
fn is_py_space(c: char) -> bool {
    NOSPACE.contains(&(c as u32))
}

#[pyfunction]
#[allow(unused_variables)]
fn _nospace_lower(text: &Bound<'_, PyAny>) -> PyResult<String> {
    // `re.sub(r"\s+", "", str(text or "")).lower()`
    let raw: String = if !text.is_truthy()? {
        String::new()
    } else if let Ok(s) = text.extract::<String>() {
        s
    } else {
        text.str()?.to_string()
    };
    let mut out = String::with_capacity(raw.len());
    for c in raw.chars() {
        if !is_py_space(c) {
            for l in c.to_lowercase() {
                out.push(l);
            }
        }
    }
    Ok(out)
}

#[pymodule]
fn fa_search_match__nospace_lower(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(_nospace_lower, m)?)?;
    Ok(())
}
