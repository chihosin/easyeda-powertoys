//! Lossless snapshots and copy-only display edits of saved EasyEDA Pro folder projects.
mod display;
mod folder;
mod project;
mod stream;
mod strict;

pub use display::DisplayEdit;
pub use project::Project;
pub use stream::{Record, Stream};

#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("{0}")]
    Invalid(String),
    #[error(transparent)]
    Io(#[from] std::io::Error),
}

pub type Result<T> = std::result::Result<T, Error>;

impl From<serde_json::Error> for Error {
    fn from(value: serde_json::Error) -> Self {
        Self::Invalid(value.to_string())
    }
}

fn field<'a>(value: &'a serde_json::Value, key: &str) -> Result<&'a str> {
    value[key]
        .as_str()
        .ok_or_else(|| Error::Invalid(format!("Expected string field {key}")))
}

mod document;
pub mod pcb;
pub mod rules;
pub mod schematic;
pub use document::{DocumentView, Item};
pub use strict::decode as decode_json;
pub mod library;

pub mod stackup;

#[cfg(feature = "copper")]
pub mod copper;
