"""Paketet ``db`` — SQLite-state för pipeline, utredning, grafen och adminjobb.

Uppdelningen:

- ``_schema``: konstanter, schema, versionsstyrda migrationer, ``connect`` och
  ``init_schema`` samt gemensamma hjälpare.
- ``pipeline``: nedladdningar, per-PDF- och per-sida-status, kvalitet, ingest,
  LLM-korrigeringar, wpu-beslut och delta-queries.
- ``graph``: doc_entities, namnregler och grafgranskning.
- ``casebook``: utredningspärm, källbokmärken och marginalanteckningar.
- ``jobs``: admin_jobs.
- ``usage``: LLM-räknare per profil.

Konsumenter importerar fortfarande ``db`` och anropar ``db.<funktion>``. Alla
toppnivånamn i originalmodulen re-exporteras här, även privata (``_x``), så att
attributåtkomst och ``dir(db)`` fungerar som tidigare.
"""

from ._schema import (
    DEFAULT_DB as DEFAULT_DB,
)
from ._schema import (
    GRAPH_REVIEW_SCHEMA_SQL as GRAPH_REVIEW_SCHEMA_SQL,
)
from ._schema import (
    LLM_USAGE_SCHEMA_SQL as LLM_USAGE_SCHEMA_SQL,
)
from ._schema import (
    MIGRATIONS as MIGRATIONS,
)
from ._schema import (
    ROOT as ROOT,
)
from ._schema import (
    SCHEMA_SQL as SCHEMA_SQL,
)
from ._schema import (
    SCHEMA_VERSION as SCHEMA_VERSION,
)
from ._schema import (
    ActiveAdminJobError as ActiveAdminJobError,
)
from ._schema import (
    DuplicateAdminJobError as DuplicateAdminJobError,
)
from ._schema import (
    InvalidAdminJobTransition as InvalidAdminJobTransition,
)
from ._schema import (
    _add_column_if_missing as _add_column_if_missing,
)
from ._schema import (
    _column_names as _column_names,
)
from ._schema import (
    _ensure_schema_version_table as _ensure_schema_version_table,
)
from ._schema import (
    _Migration as _Migration,
)
from ._schema import (
    _migration_006_pdf_file_ocr_status as _migration_006_pdf_file_ocr_status,
)
from ._schema import (
    _migration_007_admin_jobs as _migration_007_admin_jobs,
)
from ._schema import (
    _migration_008_graph_review as _migration_008_graph_review,
)
from ._schema import (
    _migration_009_graph_name_rules as _migration_009_graph_name_rules,
)
from ._schema import (
    _migration_010_llm_usage as _migration_010_llm_usage,
)
from ._schema import (
    _record_schema_version as _record_schema_version,
)
from ._schema import (
    _set_sqlite_user_version as _set_sqlite_user_version,
)
from ._schema import (
    _state_tables as _state_tables,
)
from ._schema import (
    _table_exists as _table_exists,
)
from ._schema import (
    connect as connect,
)
from ._schema import (
    init_schema as init_schema,
)
from ._schema import (
    is_ocr_copy as is_ocr_copy,
)
from ._schema import (
    now as now,
)
from ._schema import (
    schema_version as schema_version,
)
from ._schema import (
    source_for_path as source_for_path,
)
from .casebook import (
    _json_list as _json_list,
)
from .casebook import (
    _parse_json_list as _parse_json_list,
)
from .casebook import (
    _public_bookmark_page as _public_bookmark_page,
)
from .casebook import (
    _stored_bookmark_page as _stored_bookmark_page,
)
from .casebook import (
    delete_casebook_entry as delete_casebook_entry,
)
from .casebook import (
    delete_source_annotation as delete_source_annotation,
)
from .casebook import (
    delete_source_bookmark as delete_source_bookmark,
)
from .casebook import (
    list_casebook_entries as list_casebook_entries,
)
from .casebook import (
    list_source_annotations as list_source_annotations,
)
from .casebook import (
    list_source_bookmarks as list_source_bookmarks,
)
from .casebook import (
    record_casebook_entry as record_casebook_entry,
)
from .casebook import (
    record_source_annotation as record_source_annotation,
)
from .casebook import (
    record_source_bookmark as record_source_bookmark,
)
from .casebook import (
    update_source_annotation as update_source_annotation,
)
from .graph import (
    _GRAPH_ENTITY_TYPES as _GRAPH_ENTITY_TYPES,
)
from .graph import (
    _graph_name_rule_norm as _graph_name_rule_norm,
)
from .graph import (
    _graph_name_rule_value as _graph_name_rule_value,
)
from .graph import (
    delete_graph_name_rule as delete_graph_name_rule,
)
from .graph import (
    doc_entities_extracted as doc_entities_extracted,
)
from .graph import (
    get_graph_review_decision_history as get_graph_review_decision_history,
)
from .graph import (
    get_graph_review_page as get_graph_review_page,
)
from .graph import (
    graph_review_write_transaction as graph_review_write_transaction,
)
from .graph import (
    iter_doc_entities as iter_doc_entities,
)
from .graph import (
    list_graph_name_rules as list_graph_name_rules,
)
from .graph import (
    list_graph_review_decisions as list_graph_review_decisions,
)
from .graph import (
    list_graph_review_runs as list_graph_review_runs,
)
from .graph import (
    list_graph_review_suggestions as list_graph_review_suggestions,
)
from .graph import (
    read_graph_review_snapshot as read_graph_review_snapshot,
)
from .graph import (
    record_doc_entities as record_doc_entities,
)
from .graph import (
    record_graph_review_run as record_graph_review_run,
)
from .graph import (
    reset_orphan_graph_review_decisions as reset_orphan_graph_review_decisions,
)
from .graph import (
    save_graph_name_rule as save_graph_name_rule,
)
from .graph import (
    save_graph_review_decision as save_graph_review_decision,
)
from .graph import (
    save_graph_review_suggestions as save_graph_review_suggestions,
)
from .graph import (
    set_graph_review_suggestion_status as set_graph_review_suggestion_status,
)
from .jobs import (
    _ACTIVE_ADMIN_JOB_STATUSES as _ACTIVE_ADMIN_JOB_STATUSES,
)
from .jobs import (
    _TERMINAL_ADMIN_JOB_STATUSES as _TERMINAL_ADMIN_JOB_STATUSES,
)
from .jobs import (
    _admin_job_active_slot_value as _admin_job_active_slot_value,
)
from .jobs import (
    _finish_admin_job_status_where as _finish_admin_job_status_where,
)
from .jobs import (
    claim_admin_job as claim_admin_job,
)
from .jobs import (
    create_admin_job as create_admin_job,
)
from .jobs import (
    delete_admin_job as delete_admin_job,
)
from .jobs import (
    finish_admin_job as finish_admin_job,
)
from .jobs import (
    get_active_admin_job as get_active_admin_job,
)
from .jobs import (
    get_admin_job as get_admin_job,
)
from .jobs import (
    heartbeat_admin_job as heartbeat_admin_job,
)
from .jobs import (
    list_admin_jobs as list_admin_jobs,
)
from .jobs import (
    mark_admin_job_interrupted as mark_admin_job_interrupted,
)
from .jobs import (
    request_admin_job_cancel as request_admin_job_cancel,
)
from .jobs import (
    update_admin_job_progress as update_admin_job_progress,
)
from .pipeline import (
    archive_page_reading as archive_page_reading,
)
from .pipeline import (
    clear_ocr_failures as clear_ocr_failures,
)
from .pipeline import (
    clear_ontology_extractions as clear_ontology_extractions,
)
from .pipeline import (
    clear_ontology_failure as clear_ontology_failure,
)
from .pipeline import (
    clear_tesseract_blacklisted as clear_tesseract_blacklisted,
)
from .pipeline import (
    clear_tesseract_failed as clear_tesseract_failed,
)
from .pipeline import (
    clear_wpu_decisions as clear_wpu_decisions,
)
from .pipeline import (
    count_pages_for_stem as count_pages_for_stem,
)
from .pipeline import (
    delete_ingest as delete_ingest,
)
from .pipeline import (
    delete_page_reading as delete_page_reading,
)
from .pipeline import (
    delete_page_row as delete_page_row,
)
from .pipeline import (
    delete_wpu_decisions as delete_wpu_decisions,
)
from .pipeline import (
    document_scores_by_source as document_scores_by_source,
)
from .pipeline import (
    extraktioner_med_handelser_fp as extraktioner_med_handelser_fp,
)
from .pipeline import (
    files_needing_ingest as files_needing_ingest,
)
from .pipeline import (
    files_needing_normalize as files_needing_normalize,
)
from .pipeline import (
    files_needing_quality as files_needing_quality,
)
from .pipeline import (
    find_download_by_sha1 as find_download_by_sha1,
)
from .pipeline import (
    get_bad_pages as get_bad_pages,
)
from .pipeline import (
    get_document_meta as get_document_meta,
)
from .pipeline import (
    get_ingested_mtime as get_ingested_mtime,
)
from .pipeline import (
    get_ontology_extraction as get_ontology_extraction,
)
from .pipeline import (
    get_page_markdown_map as get_page_markdown_map,
)
from .pipeline import (
    get_page_reading as get_page_reading,
)
from .pipeline import (
    get_page_row as get_page_row,
)
from .pipeline import (
    get_pages_for_stem as get_pages_for_stem,
)
from .pipeline import (
    get_pdf_file as get_pdf_file,
)
from .pipeline import (
    get_quality_page as get_quality_page,
)
from .pipeline import (
    is_downloaded as is_downloaded,
)
from .pipeline import (
    is_ocr_fully_failed as is_ocr_fully_failed,
)
from .pipeline import (
    is_tesseract_blacklisted as is_tesseract_blacklisted,
)
from .pipeline import (
    is_tesseract_done as is_tesseract_done,
)
from .pipeline import (
    is_tesseract_failed as is_tesseract_failed,
)
from .pipeline import (
    list_document_meta as list_document_meta,
)
from .pipeline import (
    list_documents_for_review as list_documents_for_review,
)
from .pipeline import (
    list_downloads_for_source as list_downloads_for_source,
)
from .pipeline import (
    list_empty_pages as list_empty_pages,
)
from .pipeline import (
    list_ingested_mtimes as list_ingested_mtimes,
)
from .pipeline import (
    list_low_quality_stems as list_low_quality_stems,
)
from .pipeline import (
    list_ocr_page_texts as list_ocr_page_texts,
)
from .pipeline import (
    list_ontology_extractions as list_ontology_extractions,
)
from .pipeline import (
    list_ontology_failures as list_ontology_failures,
)
from .pipeline import (
    list_page_readings as list_page_readings,
)
from .pipeline import (
    list_page_stems as list_page_stems,
)
from .pipeline import (
    list_page_texts_for_stem as list_page_texts_for_stem,
)
from .pipeline import (
    list_pages_matching_text as list_pages_matching_text,
)
from .pipeline import (
    list_pending_redaction_stems as list_pending_redaction_stems,
)
from .pipeline import (
    list_redo_pages as list_redo_pages,
)
from .pipeline import (
    list_rescan_candidates as list_rescan_candidates,
)
from .pipeline import (
    list_surya_fallback_candidates as list_surya_fallback_candidates,
)
from .pipeline import (
    list_swedish_pages as list_swedish_pages,
)
from .pipeline import (
    list_tesseract_blacklisted_stems as list_tesseract_blacklisted_stems,
)
from .pipeline import (
    list_tesseract_done_stems as list_tesseract_done_stems,
)
from .pipeline import (
    list_tesseract_failed_stems as list_tesseract_failed_stems,
)
from .pipeline import (
    list_tesseract_skip_stems as list_tesseract_skip_stems,
)
from .pipeline import (
    list_worst_quality as list_worst_quality,
)
from .pipeline import (
    list_wpu_decisions_with_ocr as list_wpu_decisions_with_ocr,
)
from .pipeline import (
    llm_corrected as llm_corrected,
)
from .pipeline import (
    mark_llm_corrected as mark_llm_corrected,
)
from .pipeline import (
    mark_merged as mark_merged,
)
from .pipeline import (
    mark_normalized as mark_normalized,
)
from .pipeline import (
    mark_redaction_checked as mark_redaction_checked,
)
from .pipeline import (
    mark_surya_failed as mark_surya_failed,
)
from .pipeline import (
    mark_tesseract_blacklisted as mark_tesseract_blacklisted,
)
from .pipeline import (
    mark_tesseract_done as mark_tesseract_done,
)
from .pipeline import (
    mark_tesseract_failed as mark_tesseract_failed,
)
from .pipeline import (
    mark_wpu_decided as mark_wpu_decided,
)
from .pipeline import (
    page_exists as page_exists,
)
from .pipeline import (
    page_read_with as page_read_with,
)
from .pipeline import (
    page_scores_by_engine as page_scores_by_engine,
)
from .pipeline import (
    prune_document_meta as prune_document_meta,
)
from .pipeline import (
    quality_histogram as quality_histogram,
)
from .pipeline import (
    quality_source_type as quality_source_type,
)
from .pipeline import (
    record_download as record_download,
)
from .pipeline import (
    record_ingest as record_ingest,
)
from .pipeline import (
    record_ontology_failure as record_ontology_failure,
)
from .pipeline import (
    record_page as record_page,
)
from .pipeline import (
    record_quality as record_quality,
)
from .pipeline import (
    record_quality_page as record_quality_page,
)
from .pipeline import (
    redaction_checked as redaction_checked,
)
from .pipeline import (
    reset_pipeline_state_for_stem as reset_pipeline_state_for_stem,
)
from .pipeline import (
    reset_redaction_state as reset_redaction_state,
)
from .pipeline import (
    retry_tesseract_blacklisted as retry_tesseract_blacklisted,
)
from .pipeline import (
    touch_text_mtime as touch_text_mtime,
)
from .pipeline import (
    upsert_document_meta as upsert_document_meta,
)
from .pipeline import (
    upsert_ontology_extraction as upsert_ontology_extraction,
)
from .pipeline import (
    upsert_pdf_file as upsert_pdf_file,
)
from .pipeline import (
    wpu_decided as wpu_decided,
)
from .translations import (
    get_translation as get_translation,
)
from .translations import (
    list_foreign_pages as list_foreign_pages,
)
from .translations import (
    save_translation as save_translation,
)
from .translations import (
    translation_statuses as translation_statuses,
)
from .unmasking import (
    count_unmask_review_items as count_unmask_review_items,
)
from .unmasking import (
    count_unmask_target_errors as count_unmask_target_errors,
)
from .unmasking import (
    create_unmask_run as create_unmask_run,
)
from .unmasking import (
    finish_unmask_run as finish_unmask_run,
)
from .unmasking import (
    get_unmask_target_result as get_unmask_target_result,
)
from .unmasking import (
    list_accepted_unmask_suggestions as list_accepted_unmask_suggestions,
)
from .unmasking import (
    list_unmask_review_items as list_unmask_review_items,
)
from .unmasking import (
    list_unmask_runs as list_unmask_runs,
)
from .unmasking import (
    list_unmask_target_stems as list_unmask_target_stems,
)
from .unmasking import (
    list_unmask_targets as list_unmask_targets,
)
from .unmasking import (
    record_unmask_result as record_unmask_result,
)
from .unmasking import (
    save_unmask_suggestions as save_unmask_suggestions,
)
from .unmasking import (
    set_unmask_suggestion_status as set_unmask_suggestion_status,
)
from .unmasking import (
    sync_unmask_targets as sync_unmask_targets,
)
from .unmasking import (
    unmask_counts as unmask_counts,
)
from .usage import (
    _LLM_USAGE_COLUMNS as _LLM_USAGE_COLUMNS,
)
from .usage import (
    add_llm_usage as add_llm_usage,
)
from .usage import (
    delete_llm_usage as delete_llm_usage,
)
from .usage import (
    get_llm_usage as get_llm_usage,
)
from .usage import (
    rename_llm_usage as rename_llm_usage,
)
from .verifications import (
    clear_verification_failure as clear_verification_failure,
)
from .verifications import (
    list_ontology_verifications as list_ontology_verifications,
)
from .verifications import (
    list_sample_draws as list_sample_draws,
)
from .verifications import (
    list_verification_failures as list_verification_failures,
)
from .verifications import (
    record_sample_draws as record_sample_draws,
)
from .verifications import (
    record_verification_failure as record_verification_failure,
)
from .verifications import (
    revoke_verifications as revoke_verifications,
)
from .verifications import (
    upsert_ontology_verification as upsert_ontology_verification,
)
from .verifications import (
    verified_observation_ids as verified_observation_ids,
)

__all__ = [
    "get_translation",
    "list_foreign_pages",
    "save_translation",
    "translation_statuses",
    "ActiveAdminJobError",
    "add_llm_usage",
    "claim_admin_job",
    "clear_ocr_failures",
    "clear_tesseract_blacklisted",
    "clear_tesseract_failed",
    "clear_wpu_decisions",
    "connect",
    "count_unmask_review_items",
    "count_unmask_target_errors",
    "create_unmask_run",
    "finish_unmask_run",
    "get_unmask_target_result",
    "list_accepted_unmask_suggestions",
    "list_unmask_review_items",
    "list_unmask_runs",
    "list_unmask_target_stems",
    "list_unmask_targets",
    "record_unmask_result",
    "save_unmask_suggestions",
    "set_unmask_suggestion_status",
    "sync_unmask_targets",
    "unmask_counts",
    "count_pages_for_stem",
    "create_admin_job",
    "DEFAULT_DB",
    "delete_admin_job",
    "delete_casebook_entry",
    "delete_graph_name_rule",
    "delete_ingest",
    "delete_llm_usage",
    "delete_source_annotation",
    "delete_source_bookmark",
    "delete_wpu_decisions",
    "doc_entities_extracted",
    "DuplicateAdminJobError",
    "files_needing_ingest",
    "files_needing_normalize",
    "files_needing_quality",
    "find_download_by_sha1",
    "finish_admin_job",
    "get_active_admin_job",
    "get_admin_job",
    "get_bad_pages",
    "get_graph_review_decision_history",
    "get_graph_review_page",
    "get_ingested_mtime",
    "get_llm_usage",
    "get_page_markdown_map",
    "get_pages_for_stem",
    "get_pdf_file",
    "GRAPH_REVIEW_SCHEMA_SQL",
    "graph_review_write_transaction",
    "heartbeat_admin_job",
    "init_schema",
    "InvalidAdminJobTransition",
    "is_downloaded",
    "is_ocr_fully_failed",
    "is_tesseract_blacklisted",
    "is_tesseract_done",
    "is_tesseract_failed",
    "iter_doc_entities",
    "list_admin_jobs",
    "list_casebook_entries",
    "list_downloads_for_source",
    "list_graph_name_rules",
    "list_graph_review_decisions",
    "list_graph_review_runs",
    "list_graph_review_suggestions",
    "list_ingested_mtimes",
    "list_low_quality_stems",
    "list_ocr_page_texts",
    "list_page_stems",
    "list_page_texts_for_stem",
    "list_pages_matching_text",
    "list_pending_redaction_stems",
    "list_redo_pages",
    "list_source_annotations",
    "list_source_bookmarks",
    "list_surya_fallback_candidates",
    "list_tesseract_blacklisted_stems",
    "list_tesseract_done_stems",
    "list_tesseract_failed_stems",
    "list_tesseract_skip_stems",
    "list_worst_quality",
    "list_swedish_pages",
    "quality_histogram",
    "quality_source_type",
    "get_quality_page",
    "document_scores_by_source",
    "page_scores_by_engine",
    "list_wpu_decisions_with_ocr",
    "llm_corrected",
    "LLM_USAGE_SCHEMA_SQL",
    "mark_admin_job_interrupted",
    "mark_llm_corrected",
    "mark_merged",
    "mark_normalized",
    "mark_redaction_checked",
    "mark_surya_failed",
    "mark_tesseract_blacklisted",
    "mark_tesseract_done",
    "mark_tesseract_failed",
    "mark_wpu_decided",
    "MIGRATIONS",
    "now",
    "page_exists",
    "read_graph_review_snapshot",
    "record_casebook_entry",
    "record_doc_entities",
    "record_download",
    "record_graph_review_run",
    "record_ingest",
    "upsert_document_meta",
    "prune_document_meta",
    "get_document_meta",
    "list_document_meta",
    "upsert_ontology_extraction",
    "get_ontology_extraction",
    "extraktioner_med_handelser_fp",
    "clear_ontology_extractions",
    "list_ontology_extractions",
    "list_ontology_failures",
    "record_ontology_failure",
    "clear_ontology_failure",
    "upsert_ontology_verification",
    "list_ontology_verifications",
    "verified_observation_ids",
    "record_verification_failure",
    "clear_verification_failure",
    "list_verification_failures",
    "revoke_verifications",
    "record_sample_draws",
    "list_sample_draws",
    "record_page",
    "record_quality",
    "record_quality_page",
    "record_source_annotation",
    "record_source_bookmark",
    "redaction_checked",
    "rename_llm_usage",
    "request_admin_job_cancel",
    "reset_orphan_graph_review_decisions",
    "reset_pipeline_state_for_stem",
    "reset_redaction_state",
    "retry_tesseract_blacklisted",
    "ROOT",
    "save_graph_name_rule",
    "save_graph_review_decision",
    "save_graph_review_suggestions",
    "SCHEMA_SQL",
    "SCHEMA_VERSION",
    "schema_version",
    "set_graph_review_suggestion_status",
    "is_ocr_copy",
    "source_for_path",
    "touch_text_mtime",
    "update_admin_job_progress",
    "update_source_annotation",
    "upsert_pdf_file",
    "wpu_decided",
    "_ACTIVE_ADMIN_JOB_STATUSES",
    "_add_column_if_missing",
    "_admin_job_active_slot_value",
    "_column_names",
    "_ensure_schema_version_table",
    "_finish_admin_job_status_where",
    "_GRAPH_ENTITY_TYPES",
    "_graph_name_rule_norm",
    "_graph_name_rule_value",
    "_json_list",
    "_LLM_USAGE_COLUMNS",
    "_Migration",
    "_migration_006_pdf_file_ocr_status",
    "_migration_007_admin_jobs",
    "_migration_008_graph_review",
    "_migration_009_graph_name_rules",
    "_migration_010_llm_usage",
    "_parse_json_list",
    "_public_bookmark_page",
    "_record_schema_version",
    "_set_sqlite_user_version",
    "_state_tables",
    "_stored_bookmark_page",
    "_table_exists",
    "_TERMINAL_ADMIN_JOB_STATUSES",
]
