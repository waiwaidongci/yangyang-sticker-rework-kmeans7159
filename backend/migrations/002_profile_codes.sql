-- Profile-code handoff board: versions, code lineage, groups and inspections.
CREATE TABLE profile_code_versions (
    version_no integer PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    run_id uuid NOT NULL UNIQUE REFERENCES runs(id),
    dataset_sha256 char(64) NOT NULL,
    status text NOT NULL CHECK (status IN ('active','superseded','withdrawn')),
    predecessor_version_no integer REFERENCES profile_code_versions(version_no),
    published_by uuid NOT NULL REFERENCES users(id),
    published_at timestamptz NOT NULL DEFAULT now(),
    withdrawn_at timestamptz
);
CREATE INDEX profile_versions_status ON profile_code_versions (status, version_no);

CREATE TABLE profile_codes (
    profile_code text PRIMARY KEY,
    first_version_no integer NOT NULL REFERENCES profile_code_versions(version_no),
    current_version_no integer NOT NULL REFERENCES profile_code_versions(version_no),
    profile_label text NOT NULL,
    reserved boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE profile_version_groups (
    version_no integer NOT NULL REFERENCES profile_code_versions(version_no),
    profile_label text NOT NULL,
    profile_code text NOT NULL REFERENCES profile_codes(profile_code),
    match_kind text NOT NULL CHECK (match_kind IN ('unchanged','split','merged','fresh')),
    predecessor_codes jsonb NOT NULL CHECK (jsonb_typeof(predecessor_codes) = 'array'),
    microzones jsonb NOT NULL CHECK (jsonb_typeof(microzones) = 'array'),
    PRIMARY KEY (version_no, profile_label)
);

CREATE TABLE profile_inspections (
    id uuid PRIMARY KEY,
    version_no integer NOT NULL REFERENCES profile_code_versions(version_no),
    microzone_id text NOT NULL,
    board text NOT NULL,
    position integer NOT NULL,
    profile_label text NOT NULL,
    profile_code text NOT NULL REFERENCES profile_codes(profile_code),
    basis jsonb NOT NULL,
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open','returned')),
    opened_by uuid NOT NULL REFERENCES users(id),
    opened_at timestamptz NOT NULL DEFAULT now(),
    returned_at timestamptz,
    UNIQUE (version_no, microzone_id)
);
CREATE INDEX profile_inspections_state ON profile_inspections (state, opened_at);
