//! Rust port of extractors.ledger.dates._valid_date
//! (scripts/extractors/ledger/dates.py:14).
//! Mirrors datetime.date(y, m, d) validity: proleptic Gregorian calendar,
//! year 1..=9999. Only ValueError maps to False; other types raise upstream.

use pyo3::prelude::*;

fn is_leap(y: i64) -> bool {
    y % 4 == 0 && (y % 100 != 0 || y % 400 == 0)
}

fn days_in_month(y: i64, m: i64) -> i64 {
    match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => {
            if is_leap(y) {
                29
            } else {
                28
            }
        }
        _ => 0,
    }
}

#[pyfunction]
#[allow(unused_variables)]
fn _valid_date(y: &Bound<'_, PyAny>, m: &Bound<'_, PyAny>, d: &Bound<'_, PyAny>) -> PyResult<bool> {
    // datetime.date() takes ints (bool is an int); anything else raises TypeError
    // the same way the extract below does.
    let y: i64 = y.extract()?;
    let m: i64 = m.extract()?;
    let d: i64 = d.extract()?;
    if !(1..=9999).contains(&y) {
        return Ok(false);
    }
    let dim = days_in_month(y, m);
    Ok(dim > 0 && (1..=dim).contains(&d))
}

#[pymodule]
fn fa_extractors_ledger_dates__valid_date(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(_valid_date, m)?)?;
    Ok(())
}
