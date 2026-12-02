//! Rust port of search.lang.strip_particle (scripts/search/lang.py:114).

use pyo3::prelude::*;

const KOREAN_PARTICLES: &[&str] = &[
    "에서", "으로", "에게", "까지", "부터", "보다", "처럼", "을", "를", "이", "가", "은",
    "는", "의", "에", "로", "과", "와", "도", "만", "나", "이나",
];

/// Mirrors `word[: -len(p)]` on code points; byte cut is safe on a char-boundary suffix.
fn strip_owned(word: &str) -> &str {
    let wl: usize = word.chars().count();
    if wl <= 2 {
        return word;
    }
    for p in KOREAN_PARTICLES {
        let pl: usize = p.chars().count();
        if wl > pl + 1 && word.ends_with(p) {
            return &word[..word.len() - p.len()];
        }
    }
    word
}

#[pyfunction]
#[allow(unused_variables)]
fn strip_particle(word: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    // `if not word ...: return word` — falsy values pass through untouched.
    if !word.is_truthy()? {
        return Ok(word.clone().unbind());
    }
    let s: String = word.extract().map_err(|_| {
        pyo3::exceptions::PyTypeError::new_err("object of this type has no len()")
    })?;
    Ok(strip_owned(&s).into_pyobject(word.py()).unwrap().into_any().unbind())
}

#[pymodule]
fn fa_search_lang_strip_particle(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(strip_particle, m)?)?;
    Ok(())
}
