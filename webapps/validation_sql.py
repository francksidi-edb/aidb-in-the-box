"""SQL and constants for the Setup tab of Customs Document Validation. The statements are the cells of the notebook
"AIDB Agents - Documents Validation.ipynb", in the same order. Processing the PDFs (running the pipeline and
extracting the fields) is the Process button on the Upload tab, so the pipeline is only created here."""

MODEL_NAME = "claude_model_document_validation"
STORAGE_NAME = "customs_pdfs_storage_location"
VOLUME_NAME = "customs_pdfs_volume"
PIPELINE_NAME = "customs_pdfs"
EXTRACTOR_NAME = "customs_extractor"
VALIDATOR_NAME = "customs_validator"
TOOL_NAMES = ["list_shipments", "get_findings", "get_shipment_docs"]
# Relations the findings need; customs_val is the cleaning function (checked separately)
OBJECT_NAMES = ["customs_extracted", "customs_docs", "required_fields", "customs_findings", "customs_val"]

# :creds is the API key as JSON, {"api_key": "..."}
SETUP_MODEL_SQL = r"""
DO $do$
DECLARE
    v_name text := 'claude_model_document_validation';
BEGIN
    IF EXISTS (SELECT NULL FROM aidb.models WHERE name = v_name) THEN
        PERFORM aidb.delete_model(v_name);
    END IF;

    PERFORM aidb.create_model(
        name        => v_name,
        provider    => 'anthropic_messages',
        config      => aidb.anthropic_messages_config(model => 'claude-sonnet-5'),
        credentials => CAST(:creds AS JSONB),
        replace_credentials => true
    );
END
$do$;
"""

# :storage_location is file://<first allowed folder>/ (pgfs.allowed_local_fs_paths)
SETUP_STORAGE_SQL = r"""
DO $do$
DECLARE
    v_name text := 'customs_pdfs_storage_location';
BEGIN
    IF EXISTS (SELECT NULL FROM pgfs.list_storage_locations() WHERE name = v_name) THEN
        PERFORM pgfs.delete_storage_location(v_name);
    END IF;

    PERFORM pgfs.create_storage_location(v_name, :storage_location);
END
$do$;
"""

SETUP_VOLUME_SQL = r"""
DO $do$
DECLARE
    v_schema text := 'public';
    v_name text := 'customs_pdfs_volume';
    v_fullname text := v_schema || '.' || v_name;
BEGIN
    IF EXISTS (SELECT NULL FROM aidb.volumes WHERE schema = v_schema AND volume = v_name) THEN
        PERFORM aidb.delete_volume(v_fullname);
    END IF;

    PERFORM aidb.create_volume(v_name, 'customs_pdfs_storage_location', 'validation/', 'Pdf');
END
$do$;
"""

SETUP_PIPELINE_SQL = r"""
DO $do$
DECLARE
    v_name text := 'customs_pdfs';
BEGIN
    IF EXISTS (SELECT NULL FROM aidb.pipelines WHERE name = v_name) THEN
        PERFORM aidb.delete_pipeline(v_name);
    END IF;

    PERFORM aidb.create_pipeline(
        name           => v_name,
        source         => 'customs_pdfs_volume',
        step_1         => 'ParsePdf',
        step_1_options => aidb.pdf_parse_config(method => 'Structured', allow_partial_parsing => true)
                          || jsonb_build_object('intermediate_destination', jsonb_build_object('enabled', true, 'destination', 'customs_parsed_text')),
        step_2         => 'ChunkText',
        step_2_options => aidb.chunk_text_config(desired_length => 100, max_length => 120, overlap_length => 10, strategy => 'words')
                          || jsonb_build_object('intermediate_destination', jsonb_build_object('enabled', true)),
        step_3         => 'KnowledgeBase',
        step_3_options => aidb.knowledge_base_config(model => 'bge-small-en-v1.5-f16', data_format => 'Text'),
        auto_processing => 'Disabled'
    );
END
$do$;
"""

SETUP_EXTRACTOR_SQL = r"""
DO $do$
DECLARE
    v_name text := 'customs_extractor';
BEGIN
    PERFORM aidb.delete_agent(v_name, force => true);

    PERFORM aidb.create_agent(
      name         => v_name,
      instructions => $$You extract fields from ONE customs document (commercial invoice, packing list, bill of lading / carta porte, pedimento, CBP 7501 entry summary, or USMCA certification of origin).
    Rules:
    - Return null for any field that is absent, blank, or not printed on the document. NEVER infer, guess, or copy a value from elsewhere.
    - doc_type must be exactly one of: invoice, packing_list, bol, pedimento, entry_summary, usmca_cert.
    - invoice_no is the commercial invoice number referenced on the document (e.g. INV-2026-10428). It is never a purchase order number.
    - po_no is the customer purchase order number. It has the form LETTERS-PO-DIGITS (e.g. TTAP-PO-5589).
    - Bill of lading only: the "PO / INVOICE" cell holds the PO number followed by the invoice number. Text extraction may join them with no space or line break, e.g. "ABCD-PO-1234INV-2026-0001". Split right after the digits that end the PO number: po_no = "ABCD-PO-1234", invoice_no = "INV-2026-0001". Likewise "WXYZ-PO-9876ZZ-2026-555" gives po_no "WXYZ-PO-9876" and invoice_no "ZZ-2026-555". If they are already separated, copy each as printed.
    - Numbers: digits and decimal point only, no commas or units.
    - total_goods_value: invoice = Subtotal (goods) excluding freight; pedimento = Valor Comercial USD; entry_summary = Total Entered Value. null for other doc types.
    - gross_weight_kg: total gross weight in kg. null if not shown.
    - hts_codes: every HTS / fraccion code printed, comma separated, exactly as printed (keep dots, do not pad or shorten).
    - line_qtys: for invoice and packing_list only, "PARTNO=QTY" pairs separated by semicolons, using the Part # on each line (use "various" if none).
    - origin_criteria: USMCA origin criterion letters (A-D) printed on the document, comma separated. null if none are printed.
    - signature_name / signature_date: only the name and date printed under the signature lines. null if those are blank.
    - has_vague_description: "yes" if any goods description is too generic to classify (e.g. "misc. parts"), else "no". null for doc types with no goods list.
    - missing_unit_price_lines: count of invoice line items with no unit price printed. 0 if none, null for other doc types.
    $$,
      model        => 'claude_model_document_validation', 
      output_type  => aidb.output_type(
          aidb.output_field('doc_type',                'TEXT'),
          aidb.output_field('invoice_no',              'TEXT'),
          aidb.output_field('po_no',                   'TEXT'),
          aidb.output_field('importer_name',           'TEXT'),
          aidb.output_field('importer_ein',            'TEXT'),
          aidb.output_field('currency',                'TEXT'),
          aidb.output_field('incoterm',                'TEXT'),
          aidb.output_field('seal_no',                 'TEXT'),
          aidb.output_field('hts_codes',               'TEXT'),
          aidb.output_field('line_qtys',               'TEXT'),
          aidb.output_field('total_goods_value',       'FLOAT'),
          aidb.output_field('gross_weight_kg',         'FLOAT'),
          aidb.output_field('origin_criteria',         'TEXT'),
          aidb.output_field('blanket_period_end',      'TEXT'),
          aidb.output_field('certifier_email',         'TEXT'),
          aidb.output_field('signature_name',          'TEXT'),
          aidb.output_field('signature_date',          'TEXT'),
          aidb.output_field('has_vague_description',   'TEXT'),
          aidb.output_field('missing_unit_price_lines','FLOAT')
      )
    );
END
$do$;
"""

# As in the notebook: customs_extracted is dropped with CASCADE (which also drops the views that read it, and so the
# required_fields table can then be dropped) and created again, empty. Run Process documents again afterwards.
CREATE_EXTRACTED_SQL = """
DROP TABLE IF EXISTS customs_extracted CASCADE;
CREATE TABLE customs_extracted (
    source_id text PRIMARY KEY,
    fields    jsonb,
    error     text
)
"""

CUSTOMS_VAL_AND_DOCS_SQL = r"""
CREATE OR REPLACE FUNCTION customs_val(j jsonb, k text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN lower(btrim(coalesce(j->>k, ''))) IN ('', 'null', 'n/a', 'none', 'not provided')
              THEN NULL ELSE btrim(j->>k) END
$$;

CREATE OR REPLACE VIEW customs_docs AS
SELECT source_id,
       customs_val(fields,'doc_type')                      AS doc_type,
       customs_val(fields,'invoice_no')                    AS invoice_no,
       customs_val(fields,'po_no')                         AS po_no,
       customs_val(fields,'importer_name')                 AS importer_name,
       customs_val(fields,'importer_ein')                  AS importer_ein,
       customs_val(fields,'currency')                      AS currency,
       customs_val(fields,'incoterm')                      AS incoterm,
       customs_val(fields,'seal_no')                       AS seal_no,
       customs_val(fields,'hts_codes')                     AS hts_codes,
       customs_val(fields,'line_qtys')                     AS line_qtys,
       customs_val(fields,'total_goods_value')::numeric    AS total_goods_value,
       customs_val(fields,'gross_weight_kg')::numeric      AS gross_weight_kg,
       customs_val(fields,'origin_criteria')               AS origin_criteria,
       customs_val(fields,'blanket_period_end')            AS blanket_period_end,
       customs_val(fields,'certifier_email')               AS certifier_email,
       customs_val(fields,'signature_name')                AS signature_name,
       customs_val(fields,'signature_date')                AS signature_date,
       customs_val(fields,'has_vague_description')         AS has_vague_description,
       customs_val(fields,'missing_unit_price_lines')::numeric AS missing_unit_price_lines,
       fields
FROM customs_extracted
WHERE fields IS NOT NULL;
"""

REQUIRED_FIELDS_SQL = r"""
DROP TABLE IF EXISTS required_fields;
CREATE TABLE required_fields (doc_type text, field text, rule text);
INSERT INTO required_fields VALUES
 ('invoice','invoice_no','19 CFR 141.86'),
 ('invoice','po_no','19 CFR 141.86'),
 ('invoice','importer_name','19 CFR 141.86'),
 ('invoice','importer_ein','Importer of record number'),
 ('invoice','currency','19 CFR 141.86(a)(11): currency of sale'),
 ('invoice','incoterm','Terms of sale needed for value determination'),
 ('invoice','hts_codes','HTS classification'),
 ('invoice','total_goods_value','19 CFR 141.86'),
 ('invoice','gross_weight_kg','19 CFR 141.86(a)(9)'),
 ('invoice','origin_criteria','USMCA claim needs origin criterion'),
 ('invoice','signature_name','Signed declaration'),
 ('invoice','signature_date','Signed declaration'),
 ('packing_list','invoice_no','Reference to invoice'),
 ('packing_list','gross_weight_kg','Weights required'),
 ('packing_list','line_qtys','Quantities required'),
 ('bol','invoice_no','Reference to invoice'),
 ('bol','seal_no','Seal number required for truck entry'),
 ('bol','gross_weight_kg','Weights required'),
 ('pedimento','invoice_no','Reference to invoice'),
 ('pedimento','incoterm','Incoterm'),
 ('pedimento','total_goods_value','Declared commercial value'),
 ('pedimento','gross_weight_kg','Weights required'),
 ('entry_summary','invoice_no','Reference to invoice'),
 ('entry_summary','importer_ein','CBP 7501 box 8: importer of record number'),
 ('entry_summary','hts_codes','CBP 7501 HTS'),
 ('entry_summary','total_goods_value','CBP 7501 entered value'),
 ('usmca_cert','invoice_no','Reference to shipment'),
 ('usmca_cert','origin_criteria','USMCA Art. 5.2 data element 6'),
 ('usmca_cert','blanket_period_end','USMCA Art. 5.2 data element 7'),
 ('usmca_cert','certifier_email','USMCA Art. 5.2 data element 1'),
 ('usmca_cert','signature_date','USMCA Art. 5.2 data element 8');
"""

FINDINGS_VIEW_SQL = r"""
CREATE OR REPLACE VIEW customs_findings AS
-- 5a. missing required fields (and where else in the same shipment the value exists)
SELECT d.invoice_no, d.doc_type, d.source_id,
       'MISSING_FIELD' AS finding_type,
       r.field AS detail,
       r.rule,
       (SELECT string_agg(DISTINCT o.doc_type || ': ' || customs_val(o.fields, r.field), '; ')
          FROM customs_docs o
         WHERE o.invoice_no = d.invoice_no AND o.source_id <> d.source_id
           AND customs_val(o.fields, r.field) IS NOT NULL) AS found_elsewhere
FROM customs_docs d
JOIN required_fields r ON r.doc_type = d.doc_type
WHERE customs_val(d.fields, r.field) IS NULL

UNION ALL
-- 5b. HTS codes shorter than 10 digits on invoice / entry summary
SELECT d.invoice_no, d.doc_type, d.source_id, 'SHORT_HTS', h.code,
       'U.S. HTS must be 10 digits for entry', NULL
FROM customs_docs d,
     LATERAL unnest(string_to_array(d.hts_codes, ',')) AS h(code)
WHERE d.doc_type IN ('invoice','entry_summary')
  AND length(regexp_replace(h.code, '\D', '', 'g')) < 10

UNION ALL
-- 5c. invoice line without unit price / vague description
SELECT invoice_no, doc_type, source_id,
       CASE WHEN missing_unit_price_lines > 0 THEN 'MISSING_UNIT_PRICE' ELSE 'VAGUE_DESCRIPTION' END,
       CASE WHEN missing_unit_price_lines > 0 THEN missing_unit_price_lines || ' line(s) with no unit price'
            ELSE 'Goods description too generic to classify' END,
       '19 CFR 141.86(a)(5): detailed description, unit price', NULL
FROM customs_docs
WHERE doc_type = 'invoice' AND (missing_unit_price_lines > 0 OR has_vague_description = 'yes')

UNION ALL
-- 5d. gross weight differs across documents of the same shipment
SELECT invoice_no, 'multiple', NULL, 'WEIGHT_MISMATCH',
       string_agg(doc_type || '=' || gross_weight_kg || ' kg', ', ' ORDER BY doc_type),
       'Weights must agree across documents', NULL
FROM customs_docs
WHERE gross_weight_kg IS NOT NULL AND invoice_no IS NOT NULL
GROUP BY invoice_no
HAVING count(DISTINCT gross_weight_kg) > 1

UNION ALL
-- 5e. goods value differs across invoice / pedimento / entry summary
SELECT invoice_no, 'multiple', NULL, 'VALUE_MISMATCH',
       string_agg(doc_type || '=' || total_goods_value, ', ' ORDER BY doc_type),
       'Declared value must agree across documents', NULL
FROM customs_docs
WHERE total_goods_value IS NOT NULL AND invoice_no IS NOT NULL
GROUP BY invoice_no
HAVING count(DISTINCT total_goods_value) > 1

UNION ALL
-- 5f. line quantity differs between invoice and packing list
SELECT i.invoice_no, 'multiple', NULL, 'QTY_MISMATCH',
       i.part_no || ': invoice=' || i.qty || ', packing_list=' || p.qty,
       'Invoice and packing list quantities must agree', NULL
FROM (SELECT invoice_no, split_part(x,'=',1) AS part_no,
             regexp_replace(split_part(x,'=',2), '[^0-9.]', '', 'g')::numeric AS qty
        FROM customs_docs, unnest(string_to_array(line_qtys, ';')) x
       WHERE doc_type = 'invoice' AND x LIKE '%=%') i
JOIN (SELECT invoice_no, split_part(x,'=',1) AS part_no,
             regexp_replace(split_part(x,'=',2), '[^0-9.]', '', 'g')::numeric AS qty
        FROM customs_docs, unnest(string_to_array(line_qtys, ';')) x
       WHERE doc_type = 'packing_list' AND x LIKE '%=%') p
  ON p.invoice_no = i.invoice_no AND btrim(p.part_no) = btrim(i.part_no)
WHERE i.qty <> p.qty;

-- Demo query: expect findings only for AB-2026-7731
SELECT invoice_no, doc_type, finding_type, detail, found_elsewhere
FROM customs_findings
ORDER BY invoice_no, finding_type, doc_type;
"""

SETUP_TOOLS_SQL = r"""
DO $do$
DECLARE
    v_name text := 'list_shipments';
BEGIN
    IF EXISTS (SELECT name FROM aidb.tools WHERE name = v_name) THEN
        PERFORM aidb.delete_tool(v_name);
    END IF;
    PERFORM aidb.create_sql_tool(
      name          => v_name,
      description   => 'List every shipment (by invoice number) with its number of findings.',
      sql_statement => 'SELECT d.invoice_no, count(DISTINCT d.source_id) AS documents,
                               (SELECT count(*) FROM customs_findings f WHERE f.invoice_no = d.invoice_no) AS findings
                          FROM customs_docs d WHERE d.invoice_no IS NOT NULL GROUP BY d.invoice_no ORDER BY 1',
      params        => aidb.tool_params()
    );

    v_name := 'get_findings';
    IF EXISTS (SELECT name FROM aidb.tools WHERE name = v_name) THEN
        PERFORM aidb.delete_tool(v_name);
    END IF;
    PERFORM aidb.create_sql_tool(
      name          => v_name,
      description   => 'Get validation findings (missing fields, mismatches, bad HTS codes) for one shipment by invoice number. found_elsewhere shows where a missing value appears in another document of the same shipment.',
      sql_statement => 'SELECT doc_type, finding_type, detail, rule, found_elsewhere
                          FROM customs_findings WHERE invoice_no = ${invoice_no} ORDER BY finding_type, doc_type',
      params        => aidb.tool_params(aidb.tool_param('invoice_no','TEXT','Commercial invoice number, e.g. AB-2026-7731'))
    );

    v_name := 'get_shipment_docs';
    IF EXISTS (SELECT name FROM aidb.tools WHERE name = v_name) THEN
        PERFORM aidb.delete_tool(v_name);
    END IF;
    PERFORM aidb.create_sql_tool(
      name          => v_name,
      description   => 'List the documents received for one shipment by invoice number.',
      sql_statement => 'SELECT source_id, doc_type FROM customs_docs WHERE invoice_no = ${invoice_no} ORDER BY source_id',
      params        => aidb.tool_params(aidb.tool_param('invoice_no','TEXT','Commercial invoice number'))
    );
END
$do$;
"""

SETUP_VALIDATOR_SQL = r"""
DO $do$
DECLARE
    v_name text := 'customs_validator';
BEGIN
    IF EXISTS (SELECT NULL FROM aidb.agents WHERE name = v_name) THEN
        PERFORM aidb.delete_agent(v_name, force => true);
    END IF;
    
    PERFORM aidb.create_agent(
      name         => 'customs_validator',
      instructions => $$You are a customs compliance assistant for Mexico-to-US auto parts shipments. Use list_shipments, get_shipment_docs and get_findings to answer. Never state a finding that did not come from a tool result. For each finding, say what is wrong, which document, and the fix; if found_elsewhere has a value, say it can be copied from that document. If a shipment has no findings, say it is ready to file. Be concise.$$,
      model        => 'claude_model_document_validation',
      tools        => ARRAY['list_shipments','get_shipment_docs','get_findings']
    );
END
$do$;
"""



def script(statements: list[str]) -> str:
    return "\n\n".join(s.strip().rstrip(";") + ";" for s in statements)


SETUP_VIEWS_SQL = script([CREATE_EXTRACTED_SQL, CUSTOMS_VAL_AND_DOCS_SQL, REQUIRED_FIELDS_SQL, FINDINGS_VIEW_SQL])

# group: where the status check looks. needs: steps that must be done first.
STEPS = [
    dict(key="model", title="Claude model", group="model", names=[MODEL_NAME], sql=SETUP_MODEL_SQL, needs=[]),
    dict(key="storage", title="Storage location", group="storage", names=[STORAGE_NAME],
         sql=SETUP_STORAGE_SQL, needs=[]),
    dict(key="volume", title="Volume", group="storage", names=[VOLUME_NAME], sql=SETUP_VOLUME_SQL,
         needs=["storage"]),
    dict(key="pipeline", title="PDF pipeline", group="pipeline", names=[PIPELINE_NAME], sql=SETUP_PIPELINE_SQL,
         needs=["volume"]),
    dict(key="extractor", title="Extractor agent", group="agents", names=[EXTRACTOR_NAME],
         sql=SETUP_EXTRACTOR_SQL, needs=["model"]),
    dict(key="views", title="Rules, tables, and views", group="objects", names=OBJECT_NAMES, sql=SETUP_VIEWS_SQL,
         needs=[]),
    dict(key="tools", title="SQL tools (for the validator)", group="tools", names=TOOL_NAMES, sql=SETUP_TOOLS_SQL,
         needs=["views"]),
    dict(key="validator", title="Validator agent", group="agents", names=[VALIDATOR_NAME],
         sql=SETUP_VALIDATOR_SQL, needs=["model", "tools"]),
]
STEP_BY_KEY = {s["key"]: s for s in STEPS}
GROUP_TITLES = [("model", "Model"), ("storage", "Storage and volume"), ("pipeline", "Pipeline"),
                ("objects", "Rules, tables, and views"), ("tools", "Tools"), ("agents", "Agents")]
