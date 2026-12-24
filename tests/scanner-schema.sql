CREATE TABLE analyses (
    id text primary key,
    recording_id text not null references recordings(id) on delete cascade,
    transcript_id text not null references transcripts(id) on delete cascade,
    model text not null,
    status text not null,
    request_id text,
    stop_reason text,
    input_tokens integer,
    output_tokens integer,
    cache_read_tokens integer,
    cache_write_tokens integer,
    output_json text not null,
    rejected_json text not null default '[]',
    created_at real not null
);
CREATE TABLE facts (
    id text primary key,
    section_id text not null references sections(id) on delete cascade,
    field text not null,
    value_json text not null,
    status text not null,
    segment_ids_json text not null,
    quote text not null,
    observed_at real,
    created_at real not null
);
CREATE TABLE incident_folders (
    incident_id text primary key references incidents(id) on delete cascade,
    path text not null unique,
    created_at real not null
);
CREATE TABLE incidents (
    id text primary key,
    incident_number text,
    address text,
    event_type text,
    category text,
    fire_status text,
    incident_status text,
    qualification_status text not null default 'unclassified',
    first_observed_at real,
    last_observed_at real,
    latest_material_at real,
    first_report_sent_at real,
    reported_material_at real,
    report_message_id text,
    report_thread_id text,
    closed_at real,
    created_at real not null,
    updated_at real not null
, event_type_source text);
CREATE TABLE observations (
    id text primary key,
    incident_id text not null references incidents(id) on delete cascade,
    section_id text not null references sections(id) on delete cascade,
    fact_id text not null references facts(id) on delete cascade,
    field text not null,
    value_json text not null,
    status text not null,
    link_status text not null,
    quote text not null,
    segment_ids_json text not null,
    observed_at real,
    material integer not null,
    created_at real not null
);
CREATE TABLE recordings (
    id text primary key,
    path text not null unique,
    sidecar_path text not null unique,
    source_version text not null,
    wav_sha256 text not null,
    sidecar_sha256 text not null,
    wav_size integer not null,
    wav_mtime_ns integer not null,
    sidecar_size integer not null,
    sidecar_mtime_ns integer not null,
    sample_rate integer,
    duration_seconds real,
    source_start_utc text,
    source_end_utc text,
    source_start_epoch real,
    raw_metadata_json text not null,
    created_at real not null,
    updated_at real not null
);
CREATE TABLE section_links (
    id text primary key,
    incident_id text not null references incidents(id) on delete cascade,
    section_id text not null unique references sections(id) on delete cascade,
    status text not null,
    evidence_json text not null,
    created_at real not null
);
CREATE TABLE sections (
    id text primary key,
    analysis_id text not null references analyses(id) on delete cascade,
    recording_id text not null references recordings(id) on delete cascade,
    transcript_id text not null,
    idx integer not null,
    segment_ids_json text not null,
    quote text not null,
    start_ms integer,
    end_ms integer,
    observed_at real,
    incident_related integer not null,
    proposed_decision text not null,
    proposed_incident_id text,
    proposed_basis_json text not null default '[]',
    proposed_evidence_json text not null default '{}',
    link_status text not null,
    confidence real,
    created_at real not null
);
CREATE TABLE transcripts (
    id text primary key,
    recording_id text not null unique references recordings(id) on delete cascade,
    text text not null,
    adapter text not null,
    model text not null,
    settings_json text not null,
    output_json_path text,
    working_wav_path text,
    original_sha256 text not null,
    status text not null,
    created_at real not null
);
CREATE VIEW incident_history as
select
    i.id,
    datetime(i.first_observed_at, 'unixepoch') as first_heard_utc,
    datetime(i.last_observed_at, 'unixepoch') as last_heard_utc,
    i.category, i.event_type, i.address, i.fire_status, i.incident_status,
    i.qualification_status,
    case when i.first_report_sent_at is not null then 1 else 0 end as posted,
    datetime(i.first_report_sent_at, 'unixepoch') as posted_utc,
    i.report_message_id,
    f.path as folder,
    (select group_concat(distinct json_extract(o.value_json, '$')) from observations o
       where o.incident_id = i.id and o.field = 'unit') as units,
    (select count(distinct s.recording_id) from sections s join section_links l on l.section_id = s.id
       where l.incident_id = i.id) as recordings,
    (select count(*) from observations o2 where o2.incident_id = i.id) as details_heard,
    i.first_observed_at, i.last_observed_at
from incidents i left join incident_folders f on f.incident_id = i.id;
