//! Rust port of extractors.text_extractor.clean_for_excel
//! (scripts/extractors/text_extractor.py:25).

use pyo3::prelude::*;

const NOSPACE: &[u32] = &[
    9, 10, 11, 12, 13, 28, 29, 30, 31, 32, 133, 160, 5760, 8192, 8193, 8194, 8195, 8196,
    8197, 8198, 8199, 8200, 8201, 8202, 8232, 8233, 8239, 8287, 12288,
];

#[inline]
fn is_py_space(c: char) -> bool {
    NOSPACE.contains(&(c as u32))
}

const SUFFIX: &str =
    "\n\n[... 이하 30,000자 초과 생략: 전문은 마크다운 파일 또는 웹 대시보드에서 열람 가능 ...]";

/// re.sub(r"<!--[\s\S]*?-->", "", text): non-greedy comment strip.
fn strip_comments(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while let Some(start) = rest.find("<!--") {
        out.push_str(&rest[..start]);
        let after = &rest[start + 4..];
        match after.find("-->") {
            Some(end) => rest = &after[end + 3..],
            None => {
                out.push_str(&rest[start..]);
                rest = "";
                break;
            }
        }
    }
    out.push_str(rest);
    out
}

/// re.sub(r"</?[a-zA-Z][^>]*>", " ", t): tags become one space.
fn strip_tags(s: &str) -> String {
    let t: Vec<char> = s.chars().collect();
    let mut out = String::with_capacity(s.len());
    let mut i = 0;
    while i < t.len() {
        if t[i] == '<' {
            let mut j = i + 1;
            if j < t.len() && t[j] == '/' {
                j += 1;
            }
            if j < t.len() && t[j].is_ascii_alphabetic() {
                while j < t.len() && t[j] != '>' {
                    j += 1;
                }
                if j < t.len() {
                    out.push(' ');
                    i = j + 1;
                    continue;
                }
            }
        }
        out.push(t[i]);
        i += 1;
    }
    out
}

/// re.sub(r"\n{3,}", "\n\n", t): only '\n' counts.
fn collapse_newlines(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut run = 0;
    for c in s.chars() {
        if c == '\n' {
            run += 1;
            if run <= 2 {
                out.push('\n');
            }
        } else {
            run = 0;
            out.push(c);
        }
    }
    out
}

fn trim_py(s: &str) -> &str {
    let t: Vec<char> = s.chars().collect();
    let mut a = 0;
    let mut b = t.len();
    while a < b && is_py_space(t[a]) {
        a += 1;
    }
    while b > a && is_py_space(t[b - 1]) {
        b -= 1;
    }
    let ab: usize = t[..a].iter().map(|c| c.len_utf8()).sum();
    let bb: usize = t[..b].iter().map(|c| c.len_utf8()).sum();
    &s[ab..bb]
}

/// Python t[:k] on code points (k may be negative).
fn cut_points(s: &str, k: i64) -> &str {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len() as i64;
    let take: usize = if k >= 0 {
        (k.min(n)) as usize
    } else if n + k <= 0 {
        0
    } else {
        (n + k) as usize
    };
    let bytes: usize = chars[..take].iter().map(|c| c.len_utf8()).sum();
    &s[..bytes]
}

#[pyfunction]
#[pyo3(signature = (text, max_chars = 30000))]
#[allow(unused_variables)]
fn clean_for_excel(text: &Bound<'_, PyAny>, max_chars: i64) -> PyResult<String> {
    // `if not text: return ""`
    if !text.is_truthy()? {
        return Ok(String::new());
    }
    let s: String = text.extract().map_err(|_| {
        pyo3::exceptions::PyTypeError::new_err("expected str")
    })?;
    let t = strip_comments(&s);
    let t = strip_tags(&t);
    let t = collapse_newlines(&t);
    let t = trim_py(&t);
    if (t.chars().count() as i64) > max_chars {
        Ok(format!("{}{}", cut_points(t, max_chars), SUFFIX))
    } else {
        Ok(t.to_string())
    }
}

#[pymodule]
fn fa_extractors_text_extractor_clean_for_excel(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(clean_for_excel, m)?)?;
    Ok(())
}
