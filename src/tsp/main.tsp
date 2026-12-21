import "@typespec/json-schema";
using TypeSpec.JsonSchema;

@jsonSchema
namespace EasyEDA.Index.V1;

@minLength(1)
scalar Identifier extends string;

@pattern("^[0-9a-f]{64}$")
scalar Digest extends string;

model Source {
  path: Identifier;
  document: Identifier;
  @minValue(1) line: uint32;
  type: Identifier;
  id: string | null;
}

model Board {
  uuid: Identifier;
  title: string;
  pcbs: Identifier[];
  sheets: Identifier[];
}

model Document {
  uuid: Identifier;
  kind: Identifier | null;
  path: Identifier;
  version: string | null;
  records: Record<uint32>;
}

model Summary {
  source: "saved files";
  sha256: Digest;
  files: Record<Digest>;
  duplicates: Source[];
  boards: Board[];
  documents: Document[];
  users: Record<[Identifier, Identifier, string | null][]>;
  selected?: Identifier;
}

model Pin {
  ref: string;
  pin: string;
  pad: Identifier;
  source: Source;
}

model Network {
  name: string;
  settings: Record<unknown>;
  source: Source;
  pins: Pin[];
  /** Record locations with matching netName. These are not connectivity evidence. */
  copper: Source[];
}

model Diagnostic {
  code: "INVALID_PROJECT" | "FILESYSTEM_ERROR";
  @minLength(1) message: string;
}

model Failure {
  error: Diagnostic;
}
