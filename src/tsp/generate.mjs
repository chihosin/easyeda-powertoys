import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const read = (file) => readFileSync(file, "utf8");
const staging = mkdtempSync(join(tmpdir(), "easyeda-index-"));
let schema;
try {
  execFileSync("tsp", ["compile", ".", "--warn-as-error", "--output-dir", staging], { stdio: "inherit" });
  schema = JSON.parse(read(join(staging, "@typespec/json-schema/index-v1.json")));
} finally {
  rmSync(staging, { recursive: true, force: true });
}

const defs = schema.$defs;
for (const [name, model] of Object.entries(defs)) {
  delete model.$id;
  delete model.$schema;
  defs[name] = JSON.parse(JSON.stringify(model), (key, value) => {
    if (key !== "$ref") return value;
    if (value.startsWith("#/")) return "#/$defs/" + name + value.slice(1);
    if (!value.endsWith(".json")) throw Error(value);
    return "#/$defs/" + value.slice(0, -5);
  });
}
schema.oneOf = ["Summary", "Network", "Failure"].map(name => ({ $ref: "#/$defs/" + name }));

function rustType(node) {
  if (node.$ref) {
    const target = node.$ref.slice(2).split("/").reduce((p, key) => p[key], schema);
    return target.required ? node.$ref.split("/").at(-1) : rustType(target);
  }
  if (node.anyOf) {
    if (node.anyOf.every(v => typeof v.const === "string")) return "String";
    if (node.anyOf.length === 2 && node.anyOf[1].type === "null")
      return "Option<" + rustType(node.anyOf[0]) + ">";
  }
  if (Array.isArray(node.type) && node.type.join() === "string,null") return "Option<String>";
  if (node.type === "string") return "String";
  if (node.type === "integer" && node.maximum === 4294967295) return "u32";
  if (node.prefixItems) return "(" + node.prefixItems.map(rustType).join(", ") + ")";
  if (node.type === "array") return "Vec<" + rustType(node.items) + ">";
  if (node.type === "object" && node.unevaluatedProperties)
    return "BTreeMap<String, " + rustType(node.unevaluatedProperties) + ">";
  if (!Object.keys(node).length) return "serde_json::Value";
  throw Error("Unsupported wire type " + JSON.stringify(node));
}

function rustModel([name, model]) {
  const lines = ["#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]",
    "#[serde(deny_unknown_fields)]", "pub struct " + name + " {"];
  for (const [field, prop] of Object.entries(model.properties)) {
    let type = rustType(prop);
    if (!model.required.includes(field)) {
      lines.push('    #[serde(skip_serializing_if = "Option::is_none")]');
      type = "Option<" + type + ">";
    }
    const id = ["type", "ref"].includes(field) ? "r#" + field : field;
    lines.push("    pub " + id + ": " + type + ",");
  }
  return lines.concat("}").join("\n");
}

const outputs = {
  [schema.$id]: JSON.stringify(schema, null, 2) + "\n",
  "index_v1.rs": "// Generated from main.tsp. Do not edit.\nuse std::collections::BTreeMap;\n\n" +
    Object.entries(defs).filter(([, d]) => d.required).map(rustModel).join("\n\n") + "\n",
  "index_v1.py": read("validator.py.in").replace("__MAJOR__", "1").replace("__SCHEMA__", schema.$id),
};
mkdirSync("../../contracts/generated", { recursive: true });
for (const [file, data] of Object.entries(outputs)) {
  const path = join("../../contracts/generated", file);
  if (!process.argv.includes("--check")) writeFileSync(path, data);
  else if (read(path) !== data) throw Error("Stale " + path);
}
for (const file of readdirSync("../../contracts/generated"))
  if (!(file in outputs) && file !== "__pycache__") throw Error("Unexpected output " + file);
