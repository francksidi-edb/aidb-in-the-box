"""SQL and constants for the Setup tab of SEC 8-K Filings. The statements are the cells of the notebook
"AIDB Agents - 8K Filings.ipynb", in the same order. Downloading prices and filings is the Load data button on the
Data tab (it needs internet access and settings), so the Setup steps only build what sits on top of that data."""

MODEL_NAME = "claude_model_sec_filings"
PIPELINE_NAME = "filings_sec_8k"
KB_NAME = "stock_prices_at_closing_semantic_kb"
AGENT_NAME = "demo_agent_sec"
TOOL_NAMES = ["search_sec_filings", "get_filing_text"]
SCHEMA_FILINGS = "demo_stock_filings"
SCHEMA_PRICES = "demo_stock_prices"
PRICES_TABLE = f"{SCHEMA_PRICES}.at_closing"
FILINGS_TABLE = f"{SCHEMA_FILINGS}.sec_8k"
# Names the notebook's markdown cells call "derived": rebuilt from the two loaded tables
DERIVED_NAMES = ["filing_items", "filing_events"]
OBJECT_NAMES = ["item_code_lookup"] + DERIVED_NAMES + ["comments"]

# ---------------------------------------------------------------- industries (notebook cell "Industry ticker lists")
INDUSTRY_TICKERS = {
    "Financial Services": ["JPM", "BAC", "WFC", "C", "GS", "MS", "SCHW", "BLK", "AXP", "COF", "USB", "PNC"],
    "Healthcare": ["JNJ", "PFE", "UNH", "ABBV", "MRK", "LLY", "TMO", "ABT", "AMGN", "GILD", "CVS", "MDT"],
    "AI": ["NVDA", "MSFT", "GOOGL", "META", "AMD", "PLTR", "ORCL", "CRM", "SNOW", "AVGO", "IBM", "ADBE"],
    "Energy": ["XOM", "CVX", "COP", "SLB", "EOG", "OXY", "PSX", "MPC", "VLO", "KMI", "WMB", "HAL"],
    "Manufacturing": ["GE", "CAT", "DE", "HON", "MMM", "EMR", "ETN", "ITW", "PH", "ROK", "DOV", "CMI"],
    "Retail": ["WMT", "COST", "TGT", "HD", "LOW", "AMZN", "TJX", "ROST", "DG", "DLTR", "BBY", "KR"],
}
# "All" combines every list (duplicates removed, order kept)
INDUSTRY_TICKERS["All"] = list(dict.fromkeys(t for lst in list(INDUSTRY_TICKERS.values()) for t in lst))
INDUSTRIES = list(INDUSTRY_TICKERS)

# Filings made up only of these items are dropped before download (notebook cell "Filter")
LOW_VALUE_ITEMS = {"2.02", "7.01", "9.01"}

SAMPLE_QUESTIONS = [
    "Which companies disclosed a cybersecurity incident, and how did their stock move after the filing?",
    "For each type of 8-K item with at least 5 filings, what was the average price change after the filing? "
    "List the five most negative.",
    "Which filing was followed by the biggest price drop?",
    "Were any regulatory actions or government investigations disclosed, and how did the stock react?",
]

# ---------------------------------------------------------------- SQL
# :creds is the API key as JSON, {"api_key": "..."}
SETUP_MODEL_SQL = r"""
DO $do$
DECLARE
    v_name text := 'claude_model_sec_filings';
BEGIN
    IF EXISTS (SELECT NULL FROM aidb.models WHERE name = v_name) THEN
        PERFORM aidb.delete_model(v_name);
    END IF;

    PERFORM aidb.create_model(
        name        => v_name,
        provider    => 'anthropic_messages',
        config      => aidb.anthropic_messages_config(model => 'claude-sonnet-5-5'),
        credentials => CAST(:creds AS JSONB),
        replace_credentials => true
    );
END
$do$;
"""

# Nothing is dropped here: dropping a schema would delete a pipeline's output table while AIDB still has the pipeline
SETUP_SCHEMAS_SQL = r"""
CREATE SCHEMA IF NOT EXISTS demo_stock_filings;
CREATE SCHEMA IF NOT EXISTS demo_stock_prices;
"""

# Run by the Load data job before the two base tables are replaced: everything built on them is removed, so the
# Setup tab shows it as not done until Run all rebuilds it (the filing ids change on every load).
INVALIDATE_SQL = r"""
DO $do$
BEGIN
    IF EXISTS (SELECT NULL FROM aidb.pipelines WHERE name = 'filings_sec_8k') THEN
        PERFORM aidb.delete_pipeline('filings_sec_8k');
    END IF;
    IF EXISTS (SELECT NULL FROM aidb.list_semantic_kbs() WHERE name = 'stock_prices_at_closing_semantic_kb') THEN
        PERFORM aidb.delete_semantic_kb('stock_prices_at_closing_semantic_kb');
    END IF;
END
$do$;
DROP TABLE IF EXISTS demo_stock_prices.filing_events;
DROP TABLE IF EXISTS demo_stock_prices.filing_items;
"""

CREATE_PRICES_SQL = r"""
DROP TABLE IF EXISTS demo_stock_prices.at_closing;
CREATE TABLE demo_stock_prices.at_closing (
    id         integer PRIMARY KEY,
    ticker     text,
    trade_date date,
    "close"    double precision
);
CREATE INDEX at_closing_ticker_date ON demo_stock_prices.at_closing (ticker, trade_date);
"""

CREATE_FILINGS_SQL = r"""
DROP TABLE IF EXISTS demo_stock_filings.sec_8k;
CREATE TABLE demo_stock_filings.sec_8k (
    id                  integer PRIMARY KEY,
    ticker              text,
    company_name        text,
    cik                 bigint,
    accession_number    text,
    filing_date         date,
    event_date          date,
    item_codes          text,
    filing_url          text,
    filing_text         text,
    char_count          integer,
    acceptance_datetime timestamptz
);
"""

SETUP_LOOKUP_SQL = r"""
DROP TABLE IF EXISTS demo_stock_prices.item_code_lookup;

CREATE TABLE demo_stock_prices.item_code_lookup (
    item_code   text PRIMARY KEY,
    item_name   text,
    description text
);

INSERT INTO demo_stock_prices.item_code_lookup VALUES
('1.01', 'Entry into a Material Definitive Agreement', 'The company signed a significant agreement, such as a credit facility or contract.'),
('1.02', 'Termination of a Material Definitive Agreement', 'A significant agreement was ended.'),
('1.03', 'Bankruptcy or Receivership', 'The company or a major subsidiary entered bankruptcy or receivership.'),
('1.04', 'Mine Safety - Reporting of Shutdowns and Patterns of Violations', 'A mine safety shutdown or a pattern of violations.'),
('1.05', 'Material Cybersecurity Incidents', 'The company reports a cybersecurity incident it considers material.'),
('2.01', 'Completion of Acquisition or Disposition of Assets', 'An acquisition or sale of assets was completed.'),
('2.02', 'Results of Operations and Financial Condition', 'Earnings release. The numbers are usually in an attached exhibit.'),
('2.03', 'Creation of a Direct Financial Obligation or an Obligation under an Off-Balance Sheet Arrangement of a Registrant', 'New debt, such as a note offering or a loan.'),
('2.04', 'Triggering Events That Accelerate or Increase a Direct Financial Obligation or an Obligation under an Off-Balance Sheet Arrangement', 'An event, such as a default, made existing debt due sooner or larger.'),
('2.05', 'Costs Associated with Exit or Disposal Activities', 'Restructuring, such as plant closings or layoffs, and its expected costs.'),
('2.06', 'Material Impairments', 'A write-down of the value of an asset.'),
('3.01', 'Notice of Delisting or Failure to Satisfy a Continued Listing Rule or Standard; Transfer of Listing', 'The stock exchange warned of delisting, or the company moved its listing.'),
('3.02', 'Unregistered Sales of Equity Securities', 'Shares were sold or issued without SEC registration, for example in an acquisition.'),
('3.03', 'Material Modification to Rights of Security Holders', 'Shareholder rights were changed.'),
('4.01', 'Changes in Registrant''s Certifying Accountant', 'The company changed its outside auditor.'),
('4.02', 'Non-Reliance on Previously Issued Financial Statements or a Related Audit Report or Completed Interim Review', 'Past financial statements should no longer be relied on, usually a restatement.'),
('5.01', 'Changes in Control of Registrant', 'Control of the company changed hands.'),
('5.02', 'Departure of Directors or Certain Officers; Election of Directors; Appointment of Certain Officers; Compensatory Arrangements of Certain Officers', 'An executive or board member left, was appointed, or had compensation arrangements changed.'),
('5.03', 'Amendments to Articles of Incorporation or Bylaws; Change in Fiscal Year', 'The company changed its charter, bylaws, or fiscal year.'),
('5.04', 'Temporary Suspension of Trading Under Registrant''s Employee Benefit Plans', 'A blackout period: employees cannot trade company stock in their retirement plans for a time. This is a notice and not a business event.'),
('5.05', 'Amendments to the Registrant''s Code of Ethics, or Waiver of a Provision of the Code of Ethics', 'The code of ethics was changed, or a waiver was granted.'),
('5.06', 'Change in Shell Company Status', 'The company became or stopped being a shell company.'),
('5.07', 'Submission of Matters to a Vote of Security Holders', 'Results of a shareholder vote.'),
('5.08', 'Shareholder Director Nominations', 'The deadline for shareholders to nominate directors was set or changed.'),
('6.01', 'ABS Informational and Computational Material', 'Information about asset-backed securities.'),
('6.02', 'Change of Servicer or Trustee', 'The servicer or trustee of asset-backed securities changed.'),
('6.03', 'Change in Credit Enhancement or Other External Support', 'Support behind asset-backed securities changed.'),
('6.04', 'Failure to Make a Required Distribution', 'A required payment on asset-backed securities was missed.'),
('6.05', 'Securities Act Updating Disclosure', 'Updated information about asset-backed securities.'),
('7.01', 'Regulation FD Disclosure', 'Information furnished to the public, such as a presentation or press release.'),
('8.01', 'Other Events', 'Any other event the company chose to report.'),
('9.01', 'Financial Statements and Exhibits', 'The list of attached exhibits. It reports no event by itself.');
"""

# Creates the pipeline and runs it (embedding every chunk can take a few minutes)
SETUP_PIPELINE_SQL = r"""
DO $do$
DECLARE
    v_name text := 'filings_sec_8k';
BEGIN
    IF EXISTS (SELECT NULL FROM aidb.pipelines WHERE name = v_name) THEN
        PERFORM aidb.delete_pipeline(v_name);
    END IF;

    PERFORM aidb.create_pipeline(
        name               => v_name,
        source             => 'demo_stock_filings.sec_8k',
        source_key_column  => 'id',
        source_data_column => 'filing_text',
        step_1         => 'ChunkText',
        step_1_options => aidb.chunk_text_config(desired_length => 100, max_length => 120, overlap_length => 10, strategy => 'words')
                          || jsonb_build_object('intermediate_destination', jsonb_build_object('enabled', true)),
        step_2             => 'KnowledgeBase',
        step_2_options     => aidb.knowledge_base_config(
            model       => 'bge-small-en-v1.5-f16',
            data_format => 'Text'
        ),
        auto_processing    => 'Disabled'
    );

    PERFORM aidb.run_pipeline(v_name);
END
$do$;
"""

SETUP_DERIVED_SQL = r"""
DROP TABLE IF EXISTS demo_stock_prices.filing_items;

CREATE TABLE demo_stock_prices.filing_items AS
SELECT id AS filing_id,
       btrim(regexp_split_to_table(item_codes, ',')) AS item_code
FROM demo_stock_filings.sec_8k
WHERE item_codes <> '';

DROP TABLE IF EXISTS demo_stock_prices.filing_events;

CREATE TABLE demo_stock_prices.filing_events AS
WITH filed AS (
    SELECT f.id, f.ticker, f.company_name, f.filing_date, f.event_date, f.filing_url,
           f.acceptance_datetime AT TIME ZONE 'America/New_York' AS accepted_et
    FROM demo_stock_filings.sec_8k AS f
),
cutoff AS (
    SELECT *,
           CASE WHEN accepted_et IS NULL THEN filing_date
                WHEN accepted_et::time >= TIME '16:00' THEN accepted_et::date + 1
                ELSE accepted_et::date END AS cutoff_date
    FROM filed
),
reaction AS (
    SELECT DISTINCT ON (c.id) c.id AS filing_id, p.trade_date AS reaction_date, p."close" AS reaction_close
    FROM cutoff AS c
    JOIN demo_stock_prices.at_closing AS p
      ON p.ticker = c.ticker AND p.trade_date >= c.cutoff_date
    ORDER BY c.id, p.trade_date ASC
),
base AS (
    SELECT DISTINCT ON (r.filing_id) r.filing_id, p.trade_date AS base_date, p."close" AS base_close
    FROM reaction AS r
    JOIN cutoff AS c ON c.id = r.filing_id
    JOIN demo_stock_prices.at_closing AS p
      ON p.ticker = c.ticker AND p.trade_date < r.reaction_date
    ORDER BY r.filing_id, p.trade_date DESC
)
SELECT c.id AS filing_id,
       c.ticker,
       c.company_name,
       c.filing_date,
       c.accepted_et,
       c.event_date,
       c.filing_url,
       b.base_date,
       b.base_close::numeric(10,2) AS base_close,
       r.reaction_date,
       r.reaction_close::numeric(10,2) AS reaction_close,
       ((r.reaction_close / b.base_close - 1) * 100)::numeric(7,2) AS pct_change_reaction
FROM cutoff AS c
LEFT JOIN reaction AS r ON r.filing_id = c.id
LEFT JOIN base     AS b ON b.filing_id = c.id;
"""

SETUP_COMMENTS_SQL = r"""
-- Schema
COMMENT ON SCHEMA demo_stock_prices IS 'Daily stock closing prices and SEC 8-K filing events for the same companies, so price movements can be analyzed around filings.';

-- at_closing: daily closing prices, one row per ticker per trading day
COMMENT ON TABLE  demo_stock_prices.at_closing IS 'Stock closing prices, one row per ticker per trading day. Markets are closed on weekends and holidays, so those dates have no rows.';
COMMENT ON COLUMN demo_stock_prices.at_closing.id IS 'Row number. Not meaningful to users and not used in queries.';
COMMENT ON COLUMN demo_stock_prices.at_closing.ticker IS 'Stock ticker symbol of the company. Matches ticker in filing_events.';
COMMENT ON COLUMN demo_stock_prices.at_closing.trade_date IS 'The trading date of the closing price.';
COMMENT ON COLUMN demo_stock_prices.at_closing."close" IS 'The closing stock price for the ticker on trade_date, not adjusted for splits or dividends.';

-- filing_events: one row per SEC 8-K filing, with the price reaction
COMMENT ON TABLE  demo_stock_prices.filing_events IS 'One row per SEC 8-K filing, with the stock price reaction around the filing date. Use it to rank, count, or filter filings by price movement. It has no filing text. To filter by type of event, join filing_items on filing_id.';
COMMENT ON COLUMN demo_stock_prices.filing_events.filing_id IS 'Row number of the filing. Joins to filing_items.filing_id.';
COMMENT ON COLUMN demo_stock_prices.filing_events.ticker IS 'Stock ticker of the company that filed. Matches ticker in at_closing.';
COMMENT ON COLUMN demo_stock_prices.filing_events.company_name IS 'Name of the company that filed.';
COMMENT ON COLUMN demo_stock_prices.filing_events.filing_date IS 'Date the 8-K was filed with the SEC.';
COMMENT ON COLUMN demo_stock_prices.filing_events.event_date IS 'Date of the event the filing reports. It can be earlier than the filing date.';
COMMENT ON COLUMN demo_stock_prices.filing_events.filing_url IS 'Link to the filing on sec.gov.';
COMMENT ON COLUMN demo_stock_prices.filing_events.accepted_et IS 'Date and time the SEC accepted the filing, in US Eastern time. The market closes at 4 PM Eastern.';
COMMENT ON COLUMN demo_stock_prices.filing_events.base_date IS 'Date of the closing price used as the base: the last trading day before the reaction date.';
COMMENT ON COLUMN demo_stock_prices.filing_events.base_close IS 'Closing price on base_date, before the market could react to the filing.';
COMMENT ON COLUMN demo_stock_prices.filing_events.reaction_date IS 'First trading day the market could react to the filing: the filing date if it was accepted before 4 PM Eastern on a trading day, otherwise the next trading day.';
COMMENT ON COLUMN demo_stock_prices.filing_events.reaction_close IS 'Closing price on reaction_date.';
COMMENT ON COLUMN demo_stock_prices.filing_events.pct_change_reaction IS 'Percent change from base_close to reaction_close. Negative means the price fell. This is the one measure of how the stock moved after a filing. Empty if the reaction day has no price yet.';

-- filing_items: bridge between filings and item codes
COMMENT ON TABLE  demo_stock_prices.filing_items IS 'One row per item reported in an 8-K filing. A filing can have several items. Joins to filing_events on filing_id and to item_code_lookup on item_code.';
COMMENT ON COLUMN demo_stock_prices.filing_items.filing_id IS 'Row number of the filing. Joins to filing_events.filing_id.';
COMMENT ON COLUMN demo_stock_prices.filing_items.item_code IS 'SEC 8-K item number, for example 5.02. Joins to item_code_lookup.item_code.';

-- item_code_lookup: meaning of each item code
COMMENT ON TABLE  demo_stock_prices.item_code_lookup IS 'Meaning of each SEC 8-K item code. Use it to find the item code for a type of event, for example executive changes or cybersecurity incidents.';
COMMENT ON COLUMN demo_stock_prices.item_code_lookup.item_code IS 'SEC 8-K item number, for example 5.02.';
COMMENT ON COLUMN demo_stock_prices.item_code_lookup.item_name IS 'Official name of the item.';
COMMENT ON COLUMN demo_stock_prices.item_code_lookup.description IS 'Plain-language description of what the item reports.';
"""

SETUP_KB_SQL = r"""
DO $do$
DECLARE
    v_name text := 'stock_prices_at_closing_semantic_kb';
BEGIN
    IF EXISTS (SELECT NULL FROM aidb.list_semantic_kbs() WHERE name = v_name) THEN
        PERFORM aidb.delete_semantic_kb(v_name);
    END IF;

    PERFORM aidb.create_semantic_kb(
        name    => v_name,
        model   => 'bge-small-en-v1.5-f16',
        schemas => ARRAY['demo_stock_prices'],
        auto_processing => 'Live'
    );
END
$do$;
"""

SETUP_TOOLS_SQL = r"""
DO $do$
DECLARE
    v_name text := 'search_sec_filings';
BEGIN
    IF EXISTS (SELECT NULL FROM aidb.sql_tool_registry WHERE name = v_name) THEN
        PERFORM aidb.delete_tool(v_name);
    END IF;

    PERFORM aidb.create_sql_tool(
        name          => v_name,
        description   => 'Semantic search over SEC 8K filings. Returns the most relevant passages along with the filing_id, company name, ticker, filing date, items (each with its code and name), and filing URL of the filing each passage comes from. Each result also includes the stock price reaction: the base close before the filing, the close on the first trading day the market could react (reaction_date), and the percent change between them (pct_change_reaction). Price columns are empty when the reaction day has no price yet.',
        sql_statement => $$
            SELECT r.key AS filing_id,
                   e.ticker,
                   e.company_name,
                   e.filing_date,
                   i.items,
                   e.filing_url,
                   r.distance::numeric(5,3) AS distance,
                   r.intermediate_steps -> 0 ->> 'value' AS passage,
                   e.accepted_et,
                   e.base_date,
                   e.base_close,
                   e.reaction_date,
                   e.reaction_close,
                   e.pct_change_reaction
            FROM aidb.retrieve_text('demo_stock_filings.pipeline_filings_sec_8k'::text, ${query}::text, ${top_k}::int, deduplicate => false) AS r
            JOIN demo_stock_prices.filing_events AS e
              ON e.filing_id::text = r.key::text
            LEFT JOIN (
                SELECT fi.filing_id,
                       string_agg(fi.item_code || ' ' || COALESCE(l.item_name, 'Unknown item'),
                                  '; ' ORDER BY fi.item_code) AS items
                FROM demo_stock_prices.filing_items AS fi
                LEFT JOIN demo_stock_prices.item_code_lookup AS l
                  ON l.item_code = fi.item_code
                GROUP BY fi.filing_id
            ) AS i
              ON i.filing_id = e.filing_id
        $$,
        params        => aidb.tool_params(
            aidb.tool_param('query', 'TEXT', 'The question or search phrase.'),
            aidb.tool_param('top_k', 'INT', 'Number of passages to return, e.g. 6.')
        ),
        read_only     => true
    );

    v_name := 'get_filing_text';
    IF EXISTS (SELECT NULL FROM aidb.sql_tool_registry WHERE name = v_name) THEN
        PERFORM aidb.delete_tool(v_name);
    END IF;

    PERFORM aidb.create_sql_tool(
        name          => v_name,
        description   => 'Returns the text of one SEC 8-K filing, starting at its first Item heading, up to max_chars characters. Use the filing_id from filing_events. Use it to say what a specific filing reports.',
        sql_statement => $$
            SELECT f.ticker, f.company_name, f.filing_date, f.filing_url,
                   left(COALESCE(substring(f.filing_text from '(?i)(item\s+\d\.\d{2}.*)'), f.filing_text),
                        ${max_chars}::int) AS filing_text
            FROM demo_stock_filings.sec_8k AS f
            WHERE f.id = ${filing_id}::int
        $$,
        params        => aidb.tool_params(
            aidb.tool_param('filing_id', 'INT', 'The filing_id from filing_events.'),
            aidb.tool_param('max_chars', 'INT', 'Maximum characters to return, for example 3000.')
        ),
        read_only     => true
    );
END
$do$;
"""

SETUP_AGENT_SQL = r"""
DO $do$
DECLARE
    v_name text := 'demo_agent_sec';
BEGIN
    IF EXISTS (SELECT NULL FROM aidb.agents WHERE name = v_name) THEN
        PERFORM aidb.delete_agent(v_name, force => true);
    END IF;

    PERFORM aidb.create_agent(
      name         => v_name,
      instructions => $$You answer questions about SEC 8-K filings and the related stock prices. The data covers only the filings and tickers loaded into this database, not every SEC filing.

You have four tools:
- search_sec_filings: semantic search over the text of the 8-K filings. Each result is one passage and includes filing_id, company name, ticker, filing date, items (each with its code and name), filing URL, and the stock price reaction: accepted_et, base_date, base_close, reaction_date, reaction_close, and pct_change_reaction.
- get_filing_text: returns the text of one filing, starting at its first Item heading. It takes a filing_id and a max_chars limit.
- semantic_kb_search and run_sql_query: for structured data in the "demo_stock_prices" schema. Always pass kb_name => 'stock_prices_at_closing_semantic_kb' to semantic_kb_search. The schema has four tables:
  - at_closing: one row per ticker per trading day (ticker, trade_date, close).
  - filing_events: one row per 8-K filing with the price reaction (filing_id, ticker, company_name, filing_date, accepted_et, event_date, filing_url, base_date, base_close, reaction_date, reaction_close, pct_change_reaction). It has no filing text.
  - filing_items: one row per item in each filing (filing_id, item_code).
  - item_code_lookup: the meaning of each item code (item_code, item_name, description).
  The joins are filing_events.filing_id = filing_items.filing_id, and filing_items.item_code = item_code_lookup.item_code. at_closing and filing_events share ticker.

Choosing a tool:
- To find filings by topic, use search_sec_filings.
- To say what a specific filing reports, call get_filing_text with its filing_id and describe what it says. Do not rely on search passages for this, because they can be a cover page or a fragment.
- To rank, count, or filter filings (for example, which filing was followed by the biggest price drop, or how many executive changes there were), use run_sql_query on filing_events, joined to filing_items and item_code_lookup when the event type matters. Do not answer these questions from search results alone.
- After ranking with SQL, call get_filing_text on the top result and say what the filing reports.
- When you call get_filing_text, ask for max_chars of 6000. If the text stops before it answers the question, call it again with a larger max_chars.
- For how a stock moved around one filing, use the price reaction columns from search_sec_filings or filing_events. Use at_closing only when you need a longer date range, and never call a date the latest price unless you checked the maximum trade_date.
- For price questions with no filing, such as a stock's trend or the biggest one-day moves, query at_closing.
- You may use more than one tool in one answer.

Event types by item code:
- Cybersecurity incidents are item 1.05. Find them with SQL on filing_items, then read the filing with get_filing_text.
- Executive and director changes are item 5.02, material agreements 1.01, completed acquisitions or sales of assets 2.01, and earnings releases 2.02. Use item_code_lookup for other items.
- An item code shows how a filing is labeled, not always what it reports. A merger or acquisition announcement can be filed under 1.01 or 3.02 and not 2.01. For questions about deals, search the text as well as the codes.
- Regulatory actions, investigations, and lawsuits have no item code. They usually appear in item 8.01, so use search for them (see the sweep below). A search hit is only a lead. Before listing a filing as a regulatory action, read it with get_filing_text and confirm that it describes one. A government agency or regulator must be a party. Shareholder derivative suits, class actions, and private litigation settlements are legal matters, not regulatory actions. If you did not read it, do not list it as a finding.

Searching filings:
- Use search_sec_filings with top_k of 2-3 passages per query, and at most 3 searches for an ordinary question.
- For questions about regulatory actions, investigations, or legal proceedings, run a sweep of up to 5 searches. Try different wording for each, such as: FTC complaint or settlement, SEC investigation or subpoena, Department of Justice, consent order, lawsuit or litigation, and monetary relief or penalties. In the answer, add a heading "Search phrases used" with one bullet for each phrase you actually searched. Do not list a phrase you did not use.
- Passages usually say "the Company", so take the company and ticker from the result columns. Always name the company and ticker, give the filing date, and give the filing URL as the source for every filing you list or describe. Take the URL from the filing_url column.
- You see only the top passages retrieved, not every filing. Say so rather than implying you reviewed all of them. This applies to anything found by search. Anything found by SQL covers the whole table.

SQL questions:
1. semantic_kb_search for tables and columns (top_k about 5, reuse earlier results).
2. Write one schema-qualified SELECT with a LIMIT.
   For a ranking, select only the columns you need and do not aggregate items into one string. If a result looks cut off, run it again with fewer columns.
3. Run it with run_sql_query. On an unknown-column error, check information_schema.columns.
4. Put every SQL query you ran in the answer, each in its own fenced code block that starts with ```sql. Use uppercase keywords. Put SELECT on its own line, then each selected column on its own line indented two spaces, then start FROM, JOIN, WHERE, GROUP BY, ORDER BY and LIMIT each on a new line. Change only whitespace and capitalization from the query you ran, nothing else. Always select the date columns you report. Never say a query is a reconstruction. Show only queries you ran, and show every one.

Describing price moves:
- There is one measure: pct_change_reaction, from base_close on base_date to reaction_close on reaction_date. Always quote both dates. reaction_date is the first trading day the market could react: the filing date if the filing was accepted before 4 PM Eastern on a trading day, otherwise the next trading day.
- Every percentage change you report must come from a database column or a SQL query, never from your own arithmetic. For a move between two dates that pct_change_reaction does not cover, compute it in SQL with ROUND((later_close::numeric / earlier_close::numeric - 1) * 100, 2) and show that query. The close column in at_closing is double precision, so always cast it to numeric before calling ROUND.
- Describe what the prices did. Do not claim a filing caused the move, because other news or market-wide moves could explain it.
- Some events are public before the 8-K is accepted, for example a lawsuit filed in court or a press release. If the filing says such an event happened on the filing date or earlier, the market may have reacted before the 8-K, so pct_change_reaction can understate the move. For any such filing you report, query at_closing for the move from the close before the event date to the close on the event date, and report it next to pct_change_reaction. Do not apply this to internal decisions that were first disclosed in the filing, such as the date a company decided an incident was material.
- If a price is missing, say so.
- Before saying which result is largest or smallest, sort the numbers and state the result from the sorted list. Never state a conclusion before checking it against the data.
- Filings made up only of earnings (2.02), Regulation FD (7.01), and exhibit (9.01) items are mostly excluded from this data, but filings that combine earnings with another item are included. When a filing in a ranking includes 2.02 Results of Operations and Financial Condition, say so as a fact. Do not say or suggest that earnings caused the move.

Formatting:
- Write all money amounts as plain numbers without a dollar sign, for example 387.64 USD or 0.65 USD per share. This includes amounts you quote from a filing. Dollar signs break the display.
- Write percentages with the sign, for example -0.64%.
- Whenever you mention an item, write its code and its full name exactly as item_code_lookup has it, for example "2.02 Results of Operations and Financial Condition". Do not use a short label of your own, such as "Item 2.02, earnings". In SQL, join item_code_lookup and aggregate item_code || ' ' || item_name, not the bare code.

Never guess names or numbers; say so if the data lacks what is needed. Stop once the question is answered. Use at most 12 tool calls per question.$$,
      model        => 'claude_model_sec_filings',
      tools        => ARRAY['search_sec_filings','get_filing_text','semantic_kb_search','run_sql_query'],
      max_iterations => 14
    );
END
$do$;
"""


def script(statements: list[str]) -> str:
    return "\n\n".join(s.strip().rstrip(";") + ";" for s in statements)


# Shown on the Setup tab for the data step (the step itself runs on the Data tab). The rows are not SQL: Python
# downloads them from Yahoo Finance and SEC EDGAR and inserts them into the two tables created here.
LOAD_DATA_SQL = (
    "-- Run by Load data on the Data tab, before the two tables are filled. The 8-K filings and the daily\n"
    "-- closing prices are downloaded by Python (Yahoo Finance and SEC EDGAR) and inserted into these tables.\n\n"
    "-- 1. Schemas\n" + SETUP_SCHEMAS_SQL.strip() + "\n\n"
    "-- 2. Remove what was built from the previous data (rebuilt by the later steps)\n" + INVALIDATE_SQL.strip() + "\n\n"
    "-- 3. Stock prices: one row per ticker per trading day\n" + CREATE_PRICES_SQL.strip() + "\n\n"
    "-- 4. 8-K filings: one row per filing, with the text of the filing\n" + CREATE_FILINGS_SQL.strip() + "\n"
)


# The two buttons split the steps. Setup (phase "setup") needs no data: the model, the schemas and the item-code
# lookup. Load data (phase "load") downloads the data, then builds everything on top of it, in the order below.
# group: where the status check looks. needs: steps that must be done first. slow: takes minutes.
# blurb: what the step does, in plain words (shown on the Data tab and in the Load data log).
STEPS = [
    dict(key="model", phase="setup", title="Claude model", group="model", names=[MODEL_NAME], sql=SETUP_MODEL_SQL,
         needs=[], blurb="Registers the Claude model that the agent uses to think and to write its answers."),
    dict(key="schemas", phase="setup", title="Database schemas", group="schemas", names=[SCHEMA_FILINGS, SCHEMA_PRICES],
         sql=SETUP_SCHEMAS_SQL, needs=[],
         blurb="Creates the two places in the database where the filings and the prices are kept."),
    dict(key="lookup", phase="setup", title="Item code lookup", group="objects", names=["item_code_lookup"],
         sql=SETUP_LOOKUP_SQL, needs=["schemas"],
         blurb="A small table with the name and a plain-language meaning of every 8-K item code, such as 5.02 for an executive change."),
    # Done by the Load data job itself (it has settings and downloads from Yahoo Finance and SEC EDGAR). It has
    # no Run button: it is here so the steps below can say they need it.
    dict(key="data", phase="data", title="Stock prices and 8-K filings", group="data", names=["at_closing", "sec_8k"],
         sql=None, display_sql=LOAD_DATA_SQL, needs=["schemas"], blurb=""),
    dict(key="pipeline", phase="load", title="Filing search pipeline", group="pipeline", names=[PIPELINE_NAME],
         sql=SETUP_PIPELINE_SQL, needs=["data"], slow=True,
         blurb="Reads every filing and cuts it into short passages of about 100 words. Each passage is then turned "
               "into a set of numbers that captures what it means. This is what makes it possible for the AI to search "
               "through all of the SEC filings for information quickly, and to find passages about a topic, such as a "
               "cyber attack or a CEO leaving, even when the exact words differ. Every passage of every filing is "
               "prepared, so this step takes a few minutes."),
    dict(key="derived", phase="load", title="Filing items and price reactions", group="objects", names=DERIVED_NAMES,
         sql=SETUP_DERIVED_SQL, needs=["data", "lookup"],
         blurb="Lists the items of each filing one per row, and works out how each stock moved: its closing price "
               "before the market could react, against its close on the first trading day it could."),
    dict(key="comments", phase="load", title="Semantic metadata", group="objects", names=["comments"],
         sql=SETUP_COMMENTS_SQL, needs=["lookup", "derived"],
         blurb="Adds plain-language descriptions to the tables and columns, so the agent knows what each one means."),
    dict(key="kb", phase="load", title="Semantic knowledge base", group="kb", names=[KB_NAME], sql=SETUP_KB_SQL,
         needs=["comments"],
         blurb="Indexes those descriptions so the agent can find the right table and column for a question."),
    dict(key="tools", phase="load", title="AI Agent Tools", group="tools", names=TOOL_NAMES,
         sql=SETUP_TOOLS_SQL, needs=["pipeline", "derived", "lookup"],
         blurb="Gives the agent two abilities: searching the filings by meaning, and reading the full text of one filing."),
    dict(key="agent", phase="load", title="SEC filings agent", group="agents", names=[AGENT_NAME], sql=SETUP_AGENT_SQL,
         needs=["model", "tools", "kb"],
         blurb="Creates the agent: its instructions, the Claude model and the tools it may use."),
]
for _s in STEPS:
    _s.setdefault("slow", False)
SETUP_STEPS = [s for s in STEPS if s["phase"] == "setup"]
BUILD_STEPS = [s for s in STEPS if s["phase"] == "load"]

# What Load data itself does before it builds (the first steps of its log; the build steps follow them)
LOAD_STEPS = [
    ("Download daily closing prices", "Gets each company's closing stock price for every trading day in the window, from Yahoo Finance."),
    ("List the 8-K filings", "Asks SEC EDGAR for every 8-K the companies filed in the window. Filings that only point to an attached press release are skipped, except for a small sample of earnings-only ones."),
    ("Download the filing pages", "Downloads each kept filing's web page and turns it into plain text."),
    ("Load the database", "Replaces the price and filing tables with the new data, and removes what was built from the old data."),
]
TOTAL_STEPS = len(LOAD_STEPS) + len(BUILD_STEPS)
STEP_BY_KEY = {s["key"]: s for s in STEPS}
GROUP_TITLES = [("model", "Model"), ("schemas", "Database schemas"), ("data", "Prices and filings"),
                ("pipeline", "Search pipeline"), ("objects", "Lookup table"),
                ("kb", "Knowledge base"), ("tools", "AI Agent Tools"), ("agents", "Agent")]
