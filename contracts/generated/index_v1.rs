// Generated from main.tsp. Do not edit.
use std::collections::BTreeMap;

#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Source {
    pub path: String,
    pub document: String,
    pub line: u32,
    pub r#type: String,
    pub id: Option<String>,
}

#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Board {
    pub uuid: String,
    pub title: String,
    pub pcbs: Vec<String>,
    pub sheets: Vec<String>,
}

#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Document {
    pub uuid: String,
    pub kind: Option<String>,
    pub path: String,
    pub version: Option<String>,
    pub records: BTreeMap<String, u32>,
}

#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Summary {
    pub source: String,
    pub sha256: String,
    pub files: BTreeMap<String, String>,
    pub duplicates: Vec<Source>,
    pub boards: Vec<Board>,
    pub documents: Vec<Document>,
    pub users: BTreeMap<String, Vec<(String, String, Option<String>)>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub selected: Option<String>,
}

#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Pin {
    pub r#ref: String,
    pub pin: String,
    pub pad: String,
    pub source: Source,
}

#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Network {
    pub name: String,
    pub settings: BTreeMap<String, serde_json::Value>,
    pub source: Source,
    pub pins: Vec<Pin>,
    pub copper: Vec<Source>,
}

#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Diagnostic {
    pub code: String,
    pub message: String,
}

#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Failure {
    pub error: Diagnostic,
}
