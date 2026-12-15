"""SEC 8-K Filings: load stock prices and 8-K filings, explore the price reaction to each filing, and ask the
filings agent. Same pattern as validation.py: a Flask blueprint, a Setup tab driven by filings_sql.py, a background
job for the slow work (Load data), and an Ask tab."""
import contextvars
import json
import os
import re
import threading
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, TimeoutError, as_completed
from datetime import date, timedelta

import pandas as pd
from flask import Blueprint, request

from .common import api, db_error, db_role, execute, query, records, reply, start_job, table
from .filings_sql import (AGENT_NAME, FILINGS_TABLE, GROUP_TITLES, INDUSTRIES, INDUSTRY_TICKERS,
                          INVALIDATE_SQL, KB_NAME, LOW_VALUE_ITEMS, MODEL_NAME, OBJECT_NAMES, PIPELINE_NAME,
                          PRICES_TABLE, SAMPLE_QUESTIONS, STEP_BY_KEY, STEPS, SETUP_STEPS, BUILD_STEPS, LOAD_STEPS, TOTAL_STEPS,
                          SCHEMA_FILINGS, SCHEMA_PRICES,
                          TOOL_NAMES, CREATE_FILINGS_SQL, CREATE_PRICES_SQL)

bp = Blueprint("filings", __name__, url_prefix="/api/filings")
db_role(bp, "postgres")  # the notebooks create its objects as postgres

AGENT = os.getenv("SEC_AGENT", AGENT_NAME)
# The SEC requires every automated request to say who is asking: a real name and email.
DEFAULT_USER_AGENT = os.getenv("SEC_USER_AGENT", "Sales Inquiry salesinquiry@enterprisedb.com")
# Pause between SEC requests, shared by all download threads: 0.2 s = 5 requests per second (the limit is 10)
REQUEST_DELAY = float(os.getenv("SEC_REQUEST_DELAY", "0.2"))
DOWNLOAD_WORKERS = max(1, int(os.getenv("SEC_DOWNLOAD_WORKERS", "4")))

DEFAULTS = {"industry": "All", "days_back": 365, "earnings_sample_size": 12,
            "user_agent": DEFAULT_USER_AGENT}
DAYS_RANGE = (7, 730)

EV = f"{SCHEMA_PRICES}.filing_events"
ITEMS = f"{SCHEMA_PRICES}.filing_items"
LOOKUP = f"{SCHEMA_PRICES}.item_code_lookup"
# "5.02 Departure of Directors ...; 9.01 Financial Statements and Exhibits" for one filing
ITEMS_TEXT_SQL = f"""(SELECT string_agg(fi.item_code || ' ' || COALESCE(l.item_name, 'Unknown item'),
                                        '; ' ORDER BY fi.item_code)
                        FROM {ITEMS} fi LEFT JOIN {LOOKUP} l ON l.item_code = fi.item_code
                       WHERE fi.filing_id = e.filing_id)"""


# ---------------------------------------------------------------- small helpers
def rel_exists(name) -> bool:
    """True if the (schema-qualified) table or view exists."""
    try:
        return bool(query("SELECT to_regclass(:n) IS NOT NULL AS ok", {"n": name}).iloc[0]["ok"])
    except Exception:  # noqa: BLE001
        return False


def clean_value(v):
    """pandas missing values and NUL characters (Postgres text cannot hold them) -> something Postgres accepts."""
    if v is None:
        return None
    if isinstance(v, str):
        return v.replace("\x00", "")
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def insert_rows(table_name, columns, rows, chunk):
    """Multi-row INSERT in chunks. Uses only execute(sql, params), so it needs nothing else from common.py."""
    quoted = ", ".join(f'"{c}"' for c in columns)
    for start in range(0, len(rows), chunk):
        part = rows[start:start + chunk]
        params, groups = {}, []
        for i, row in enumerate(part):
            names = []
            for c, v in zip(columns, row):
                params[f"{c}_{i}"] = clean_value(v)
                names.append(f":{c}_{i}")
            groups.append("(" + ", ".join(names) + ")")
        execute(f"INSERT INTO {table_name} ({quoted}) VALUES " + ", ".join(groups), params)


def blank(v):
    return v is None or v == "" or (isinstance(v, float) and pd.isna(v))


def to_date(v):
    return None if blank(v) else date.fromisoformat(str(v)[:10])


def to_datetime_utc(v):
    return None if blank(v) else pd.to_datetime(v, utc=True).to_pydatetime()


def err_text(e):
    """The database's own message for a database error, otherwise the error's text."""
    return db_error(e) if hasattr(e, "orig") else str(e)


def item_set(items):
    return {x.strip() for x in (items or "").split(",") if x.strip()}


def html_to_text(html):
    """Plain text of an EDGAR 8-K web page (scripts, styles and the hidden XBRL header removed)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "ix:header"]):
        tag.decompose()
    text = soup.get_text("\n").replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


class Pacer:
    """Keeps all threads together under the SEC request limit."""

    def __init__(self, delay):
        self.delay, self.next, self.lock = delay, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next)
            self.next = at + self.delay
        if at > now:
            time.sleep(at - now)


def clean_settings(raw):
    raw = raw or {}
    industry = raw.get("industry") or DEFAULTS["industry"]
    if industry not in INDUSTRY_TICKERS:
        raise ValueError(f"Unknown industry '{industry}'. Choose from: {', '.join(INDUSTRIES)}")
    try:
        days = int(raw.get("days_back") or DEFAULTS["days_back"])
        sample = int(raw.get("earnings_sample_size", DEFAULTS["earnings_sample_size"]))
    except (TypeError, ValueError):
        raise ValueError("Days back and the earnings sample size must be whole numbers.")
    user_agent = (raw.get("user_agent") or "").strip() or DEFAULT_USER_AGENT
    if "@" not in user_agent:
        raise ValueError("The SEC requires a real name and email in the user agent, for example "
                         "'Jane Doe jane@example.com'.")
    return {"industry": industry, "days_back": max(DAYS_RANGE[0], min(DAYS_RANGE[1], days)),
            "earnings_sample_size": max(0, min(50, sample)), "user_agent": user_agent,
            "build": raw.get("build", True) is not False}  # build the search index and agent after loading


# ---------------------------------------------------------------- Load data (notebook: prices, filing list, filter,
# download, load). All the network work happens first, and the database is changed only at the end, so a failed
# download leaves a working demo as it was.
def download_prices(tickers, start, end, job):
    import yfinance as yf  # unofficial route into Yahoo Finance: fine for a demo, not for production
    data = yf.download(tickers, start=start.isoformat(), end=end.isoformat(), auto_adjust=False, progress=False)
    if data.empty:
        raise RuntimeError("Yahoo Finance returned no prices. Check the network connection or try again in a few minutes.")
    close = data["Close"]
    if isinstance(close, pd.Series):
        close = close.to_frame(tickers[0])
    close.index.name = "trade_date"
    df = (close.reset_index().melt(id_vars="trade_date", var_name="ticker", value_name="close")
          .dropna(subset=["close"]).sort_values(["ticker", "trade_date"]).reset_index(drop=True))
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date
    return df


def list_filings(tickers, start, end, session, pacer, job):
    def get_json(url):
        pacer.wait()
        resp = session.get(url, timeout=30)
        resp.raise_for_status()
        return resp.json()

    ticker_file = get_json("https://www.sec.gov/files/company_tickers.json")
    ticker_to_cik = {row["ticker"].upper(): int(row["cik_str"]) for row in ticker_file.values()}
    start_s, end_s = start.isoformat(), end.isoformat()
    rows, skipped = [], []
    for n, ticker in enumerate(tickers, start=1):
        cik = ticker_to_cik.get(ticker.upper())
        if cik is None:
            skipped.append(ticker)
            continue
        try:
            sub = get_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        except Exception:  # noqa: BLE001
            skipped.append(ticker)
            continue
        recent = sub["filings"]["recent"]
        for i in range(len(recent["form"])):
            if recent["form"][i] != "8-K" or not (start_s <= recent["filingDate"][i] <= end_s):
                continue
            accession, primary = recent["accessionNumber"][i], recent["primaryDocument"][i]
            rows.append({
                "ticker": ticker.upper(), "company_name": sub.get("name"), "cik": cik,
                "accession_number": accession, "filing_date": recent["filingDate"][i],
                "acceptance_datetime": recent["acceptanceDateTime"][i],
                "event_date": recent["reportDate"][i] or None, "item_codes": recent["items"][i] or "",
                "filing_url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{primary}",
            })
        job.progress = 0.15 + 0.15 * n / len(tickers)
    return pd.DataFrame(rows), skipped


def filter_filings(all_df, sample_size):
    """Drop filings that are only earnings / Reg FD / exhibits, then add back a repeatable sample of earnings ones."""
    sets = all_df["item_codes"].apply(item_set)
    low = sets.apply(lambda s: len(s) == 0 or s <= LOW_VALUE_ITEMS)
    keep = all_df[~low]
    pool = all_df[low & sets.apply(lambda s: "2.02" in s)]
    sample = pool.sample(n=min(sample_size, len(pool)), random_state=42)
    out = (pd.concat([keep, sample]).sort_values(["ticker", "filing_date"], ascending=[True, False])
           .reset_index(drop=True))
    return out, len(keep), len(sample)


def download_texts(df, session, pacer, job):
    def one(url):
        pacer.wait()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            resp = session.get(url, timeout=30)
            resp.raise_for_status()
            return html_to_text(resp.content)

    texts = [None] * len(df)
    errors = []
    with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as ex:
        futs = {ex.submit(one, u): i for i, u in enumerate(df["filing_url"])}
        for done, fut in enumerate(as_completed(futs), start=1):
            i = futs[fut]
            try:
                texts[i] = fut.result()
            except Exception as e:  # noqa: BLE001
                errors.append(f"{df.loc[i, 'ticker']} {df.loc[i, 'filing_date']}: {e}")
            job.progress = 0.35 + 0.5 * done / len(df)
            if done % 25 == 0 or done == len(df):
                job.say(f"  {done} of {len(df)} filings downloaded")
    return texts, errors


def load_job(job, settings):
    import requests  # imported here so the rest of the app works without the data-loading packages
    t0 = time.time()
    s = settings
    tickers = INDUSTRY_TICKERS[s["industry"]]
    end = date.today()
    start = end - timedelta(days=s["days_back"])
    session = requests.Session()
    session.headers.update({"User-Agent": s["user_agent"], "Accept-Encoding": "gzip, deflate"})
    pacer = Pacer(REQUEST_DELAY)
    total = TOTAL_STEPS if s["build"] else len(LOAD_STEPS)

    def step(n, text):
        job.say(f"Step {n} of {total}: {text}")

    if len(names_present("SELECT schema_name FROM information_schema.schemata WHERE schema_name = ANY(:n)",
                         [SCHEMA_FILINGS, SCHEMA_PRICES])) < 2:
        return {"ok": False, "message": "The database schemas do not exist yet. Open the Setup tab and click Run "
                                        "first (it creates the model, the schemas and the item code lookup)."}
    try:
        step(1, f"downloading daily closing prices for {len(tickers)} {s['industry']} tickers")
        prices = download_prices(tickers, start, end, job)
        missing = [t for t in tickers if t not in set(prices["ticker"])]
        job.say(f"✅ {len(prices):,} price rows for {prices['ticker'].nunique()} tickers"
                + (f" (no data for {', '.join(missing)})" if missing else ""))
        job.progress = 0.15

        step(2, f"listing 8-K filings from SEC EDGAR, {start} to {end}")
        all_df, skipped = list_filings(tickers, start, end, session, pacer, job)
        if all_df.empty:
            return {"ok": False, "message": "EDGAR returned no 8-K filings for this industry and period."}
        keep_df, n_keep, n_sample = filter_filings(all_df, s["earnings_sample_size"])
        job.say(f"✅ {len(all_df)} filings found; keeping {n_keep} with substance plus {n_sample} earnings-only "
                f"as a sample" + (f" (skipped: {', '.join(skipped)})" if skipped else ""))

        step(3, f"downloading {len(keep_df)} filing pages")
        texts, errors = download_texts(keep_df, session, pacer, job)
        keep_df["filing_text"] = texts
        keep_df = keep_df.dropna(subset=["filing_text"]).reset_index(drop=True)
        if keep_df.empty:
            return {"ok": False, "message": "No filing could be downloaded.", "failed": errors[:20]}
        job.say(f"✅ {len(keep_df)} filings downloaded" + (f", {len(errors)} failed" if errors else ""))
        job.progress = 0.88

        step(4, "loading the database")
        execute(INVALIDATE_SQL)  # the search index, knowledge base and derived tables are rebuilt afterwards (the build)
        execute(CREATE_PRICES_SQL)
        price_rows = [(i + 1, r.ticker, r.trade_date, float(r.close)) for i, r in enumerate(prices.itertuples())]
        insert_rows(PRICES_TABLE, ["id", "ticker", "trade_date", "close"], price_rows, chunk=1000)
        job.progress = 0.94
        execute(CREATE_FILINGS_SQL)
        filing_rows = [(i + 1, r.ticker, r.company_name, int(r.cik), r.accession_number, to_date(r.filing_date),
                        to_date(r.event_date), r.item_codes, r.filing_url, r.filing_text, len(r.filing_text),
                        to_datetime_utc(r.acceptance_datetime)) for i, r in enumerate(keep_df.itertuples())]
        insert_rows(FILINGS_TABLE, ["id", "ticker", "company_name", "cik", "accession_number", "filing_date",
                                    "event_date", "item_codes", "filing_url", "filing_text", "char_count",
                                    "acceptance_datetime"], filing_rows, chunk=20)
    except ImportError as e:
        return {"ok": False, "message": f"A Python package is missing on the app server: {e}. "
                                        "Install yfinance, requests, beautifulsoup4 and lxml."}
    except Exception as e:  # noqa: BLE001
        job.say(f"❌ {err_text(e)}")
        return {"ok": False, "message": f"Stopped: {err_text(e)}"}
    job.progress = 1.0
    job.say(f"✅ Data loaded in {int(time.time() - t0)}s")
    return {"ok": True, "message": f"Loaded {len(keep_df)} filings and {len(prices):,} price rows."
                                   + ("" if s["build"] else " Click Build search index and agent to finish."),
            "failed": errors[:20] or None}


def all_steps():
    """What Load data does, in the order of its log: its own steps, then the build steps."""
    rows = [{"title": t, "blurb": b, "slow": False} for t, b in LOAD_STEPS]
    rows += [{"title": b["title"], "blurb": b["blurb"], "slow": b["slow"]} for b in BUILD_STEPS]
    return [{**r, "n": n} for n, r in enumerate(rows, start=1)]


@bp.get("/config")
@api
def config():
    """What the Data tab needs: choices, defaults, and what is loaded now."""
    loaded = None
    if rel_exists(FILINGS_TABLE) and rel_exists(PRICES_TABLE):
        r = query(f"""SELECT (SELECT count(*) FROM {FILINGS_TABLE}) AS filings,
                             (SELECT count(DISTINCT ticker) FROM {FILINGS_TABLE}) AS companies,
                             (SELECT min(filing_date)::text FROM {FILINGS_TABLE}) AS first_filing,
                             (SELECT max(filing_date)::text FROM {FILINGS_TABLE}) AS last_filing,
                             (SELECT count(*) FROM {PRICES_TABLE}) AS price_rows,
                             (SELECT max(trade_date)::text FROM {PRICES_TABLE}) AS last_price""").iloc[0]
        loaded = {k: (None if pd.isna(v) else (int(v) if k in ("filings", "companies", "price_rows") else v))
                  for k, v in r.items()}
    return reply({"ok": True, "industries": [{"name": n, "tickers": INDUSTRY_TICKERS[n]} for n in INDUSTRIES],
                  "defaults": DEFAULTS, "days_range": list(DAYS_RANGE), "loaded": loaded, "steps": all_steps(),
                  "sample_questions": SAMPLE_QUESTIONS})


@bp.post("/load")
def load():
    try:
        settings = clean_settings(request.get_json())
    except ValueError as e:
        return reply({"ok": False, "error": str(e)})
    job = start_job(load_job, settings, key="filings-load")
    return reply({"ok": True, "job": job.id})


# ---------------------------------------------------------------- status and exploring the data
def ready() -> bool:
    return all(rel_exists(n) for n in (EV, ITEMS, LOOKUP))


@bp.get("/status")
def status():
    """Three checks: the database answers, Setup is finished (the three Setup steps), and the data is loaded."""
    try:
        query("SELECT 1")
        have = present_now()
        checks = {
            "Database connection": True,
            "Setup": all(step_done(s, have) for s in SETUP_STEPS),
            "Data loaded": step_done(STEP_BY_KEY["data"], have),
        }
        error = None
    except Exception as e:  # noqa: BLE001
        checks, error = {"Database connection": False}, db_error(e)
    return reply({"ok": True, "checks": [{"label": k, "ok": v} for k, v in checks.items()], "error": error})


@bp.get("/overview")
@api
def overview():
    if not ready():
        return reply({"ok": True, "available": False})
    m = query(f"""SELECT count(*) AS filings, count(DISTINCT ticker) AS companies,
                         count(pct_change_reaction) AS with_reaction,
                         round(avg(pct_change_reaction), 2)::float8 AS avg_move,
                         count(*) FILTER (WHERE pct_change_reaction <= -3) AS drops,
                         count(*) FILTER (WHERE pct_change_reaction >= 3) AS gains,
                         min(filing_date)::text AS first_filing, max(filing_date)::text AS last_filing
                  FROM {EV}""").iloc[0]
    metrics = {k: (None if pd.isna(v) else v.item() if hasattr(v, "item") else v) for k, v in m.items()}
    by_item = query(f"""SELECT fi.item_code, l.item_name, count(*) AS filings,
                               count(e.pct_change_reaction) AS with_reaction,
                               round(avg(e.pct_change_reaction), 2)::float8 AS avg_pct,
                               min(e.pct_change_reaction)::float8 AS worst_pct
                        FROM {ITEMS} fi
                        JOIN {EV} e ON e.filing_id = fi.filing_id
                        LEFT JOIN {LOOKUP} l ON l.item_code = fi.item_code
                        GROUP BY fi.item_code, l.item_name
                        ORDER BY count(*) DESC, fi.item_code""")
    for c in ("filings", "with_reaction"):
        by_item[c] = pd.to_numeric(by_item[c]).astype("int64")
    movers_sql = f"""SELECT e.filing_id, e.ticker, e.company_name, e.filing_date::text AS filing_date,
                            {ITEMS_TEXT_SQL} AS items, e.pct_change_reaction::float8 AS pct_change
                     FROM {EV} e WHERE e.pct_change_reaction IS NOT NULL
                     ORDER BY e.pct_change_reaction {{dir}} LIMIT 8"""
    return reply({"ok": True, "available": True, "metrics": metrics, "by_item": table(by_item),
                  "drops": table(query(movers_sql.format(dir="ASC"))),
                  "gains": table(query(movers_sql.format(dir="DESC")))})


SORTS = {"date": "e.filing_date DESC, e.ticker",
         "drop": "e.pct_change_reaction ASC NULLS LAST",
         "gain": "e.pct_change_reaction DESC NULLS LAST"}
PAGE_SIZES = (10, 20, 50, 100)  # the first is the default; anything else means all of them (capped)
MAX_ROWS = 5000


@bp.get("/filings")
@api
def filings():
    """Filings with their price reaction, one page at a time. Filters: industry, ticker, item (an item code).
    sort: date, drop, gain. size: 10, 20, 50, 100 or all. offset: where the page starts."""
    if not ready():
        return reply({"ok": True, "available": False})
    industry = (request.args.get("industry") or "").strip()
    industry = industry if industry in INDUSTRY_TICKERS and industry != "All" else None
    ticker = (request.args.get("ticker") or "").strip().upper() or None
    item = (request.args.get("item") or "").strip() or None
    order = SORTS.get(request.args.get("sort"), SORTS["date"])
    try:
        size = int(request.args.get("size") or PAGE_SIZES[0])
        offset = max(0, int(request.args.get("offset") or 0))
    except ValueError:
        size, offset = PAGE_SIZES[0], 0
    size = size if size in PAGE_SIZES else None
    params = {"inds": INDUSTRY_TICKERS[industry] if industry else None, "t": ticker, "i": item}
    where = f"""(CAST(:inds AS text[]) IS NULL OR e.ticker = ANY(CAST(:inds AS text[])))
                AND (CAST(:t AS text) IS NULL OR e.ticker = CAST(:t AS text))
                AND (CAST(:i AS text) IS NULL OR EXISTS (SELECT 1 FROM {ITEMS} x
                                                         WHERE x.filing_id = e.filing_id
                                                           AND x.item_code = CAST(:i AS text)))"""
    total = int(query(f"SELECT count(*) AS n FROM {EV} e WHERE {where}", params).iloc[0]["n"])
    if size is None:
        offset = 0
    elif offset >= total:  # the filters changed under an old page number: go to the last page that has rows
        offset = max(0, (total - 1) // size * size)
    df = query(f"""SELECT e.filing_id, e.ticker, e.company_name, e.filing_date::text AS filing_date,
                          {ITEMS_TEXT_SQL} AS items,
                          e.reaction_date::text AS reaction_date, e.base_close::float8 AS base_close,
                          e.reaction_close::float8 AS reaction_close,
                          e.pct_change_reaction::float8 AS pct_change, e.filing_url
                   FROM {EV} e
                   WHERE {where}
                   ORDER BY {order}, e.filing_id
                   LIMIT CAST(:lim AS int) OFFSET CAST(:off AS int)""",
               {**params, "lim": size if size else MAX_ROWS, "off": offset})
    # the company list follows the industry filter
    tickers = query(f"""SELECT DISTINCT e.ticker FROM {EV} e
                        WHERE CAST(:inds AS text[]) IS NULL OR e.ticker = ANY(CAST(:inds AS text[])) ORDER BY 1""",
                    {"inds": params["inds"]})["ticker"].tolist()
    codes = query(f"""SELECT DISTINCT fi.item_code AS code, l.item_name AS name
                      FROM {ITEMS} fi LEFT JOIN {LOOKUP} l ON l.item_code = fi.item_code ORDER BY 1""")
    return reply({"ok": True, "available": True, "industries": [n for n in INDUSTRIES if n != "All"],
                  "tickers": tickers, "item_codes": records(codes), "total": total, "offset": offset,
                  "size": size, "count": len(df), "filings": table(df)})


@bp.get("/filing/<int:filing_id>")
@api
def filing(filing_id):
    """One filing: its text, its price reaction, and the closing prices around it (for a small chart)."""
    if not ready():
        return reply({"ok": False, "error": "The filing tables are not built yet. Run Setup first."})
    e = query(f"""SELECT e.filing_id, e.ticker, e.company_name, e.filing_date::text AS filing_date,
                         e.accepted_et::text AS accepted_et, e.base_date::text AS base_date,
                         e.base_close::float8 AS base_close, e.reaction_date::text AS reaction_date,
                         e.reaction_close::float8 AS reaction_close, e.pct_change_reaction::float8 AS pct_change,
                         e.filing_url, {ITEMS_TEXT_SQL} AS items
                  FROM {EV} e WHERE e.filing_id = :id""", {"id": filing_id})
    if e.empty:
        return reply({"ok": False, "error": "Filing not found."})
    ev = records(e)[0]
    # Same rule as the agent's get_filing_text tool: start at the first Item heading, skipping the cover page
    t = query(rf"""SELECT left(COALESCE(substring(filing_text from '(?i)(item\s+\d\.\d{{2}}.*)'), filing_text), 8000)
                          AS text
                   FROM {FILINGS_TABLE} WHERE id = :id""", {"id": filing_id})
    prices = pd.DataFrame(columns=["trade_date", "close"])
    if ev.get("base_date") or ev.get("reaction_date"):
        anchor = ev.get("base_date") or ev.get("reaction_date")
        prices = query(f"""SELECT trade_date::text AS trade_date, "close"::float8 AS "close"
                           FROM {PRICES_TABLE}
                           WHERE ticker = :t AND trade_date BETWEEN CAST(:d AS date) - 20 AND CAST(:d AS date) + 25
                           ORDER BY trade_date""", {"t": ev["ticker"], "d": anchor})
    return reply({"ok": True, "filing": ev, "text": t["text"].iloc[0] if len(t) else None,
                  "prices": records(prices)})


# ---------------------------------------------------------------- Ask the agent
@bp.post("/ask")
def ask():
    b = request.get_json()
    cid = b.get("conversation_id") or None  # pass the id from an earlier answer to ask a follow-up
    try:
        r = query("""SELECT message, error, conversation_id
                     FROM aidb.agent_converse(CAST(:a AS text), CAST(:q AS text),
                                              conversation_id => CAST(:cid AS text))""",
                  {"a": AGENT, "q": b["question"], "cid": cid})
        row = r.iloc[0] if len(r) else None
        answer = row["message"] if row is not None and row["message"] else None
        if answer is None:
            answer = f"The agent returned an error: {row['error'] if row is not None else 'no response'}"
        new_id = row["conversation_id"] if row is not None else None
        cid = cid if new_id is None or pd.isna(new_id) else str(new_id)  # an error returns no id: keep the old one
    except Exception as e:  # noqa: BLE001
        answer = f"Could not reach the agent: {db_error(e)}"
    return reply({"ok": True, "answer": answer, "conversation_id": cid})


# ---------------------------------------------------------------- setup (the notebook's SQL, filings_sql.py)
def names_present(sql, names):
    """Which of `names` the status query finds; empty if the query cannot run (an extension or table is missing)."""
    try:
        return set(query(sql, {"n": names}).iloc[:, 0])
    except Exception:  # noqa: BLE001
        return set()


def objects_present():
    found = set()
    for name in OBJECT_NAMES:
        try:
            if name == "comments":  # the notebook's "Create database comments" cell
                ok = bool(query(f"SELECT obj_description(to_regclass('{EV}'), 'pg_class') IS NOT NULL AS ok")
                          .iloc[0]["ok"])
            else:
                ok = rel_exists(f"{SCHEMA_PRICES}.{name}")
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            found.add(name)
    return found


def present_now():
    return {
        "model": names_present("SELECT name FROM aidb.models WHERE name = ANY(:n)", [MODEL_NAME]),
        "schemas": names_present("SELECT schema_name FROM information_schema.schemata WHERE schema_name = ANY(:n)",
                                 [SCHEMA_FILINGS, SCHEMA_PRICES]),
        "data": {n for n, full in (("at_closing", PRICES_TABLE), ("sec_8k", FILINGS_TABLE)) if rel_exists(full)},
        "pipeline": names_present("SELECT name FROM aidb.pipelines WHERE name = ANY(:n)", [PIPELINE_NAME]),
        "objects": objects_present(),
        "kb": names_present("SELECT name FROM aidb.list_semantic_kbs() WHERE name = ANY(:n)", [KB_NAME]),
        "tools": names_present("SELECT name FROM aidb.tools WHERE name = ANY(:n)", TOOL_NAMES),
        "agents": names_present("SELECT name FROM aidb.agents WHERE name = ANY(:n)", [AGENT_NAME]),
    }


def step_done(step, have):
    return all(n in have[step["group"]] for n in step["names"])


STEP_ERRORS = {}  # step key -> the error of its last run, until it runs again without one


def error_text(e, secret):
    """Only the database's own message (never the SQL parameters), with the API key masked."""
    message = db_error(e)
    return message.replace(secret, "****") if secret else message


def run_step_sql(step, api_key=None):
    """Run a step. A failed step is remembered as failed (the objects of an earlier run may still exist, so the
    status check alone would show it as done)."""
    try:
        if step["key"] == "model":
            execute(step["sql"], {"creds": json.dumps({"api_key": api_key})})
        else:
            execute(step["sql"])
    except Exception as e:  # noqa: BLE001
        STEP_ERRORS[step["key"]] = error_text(e, api_key)
        raise
    STEP_ERRORS.pop(step["key"], None)


def missing_needs(step, have):
    return [STEP_BY_KEY[k]["title"] for k in step["needs"] if not step_done(STEP_BY_KEY[k], have)]


@bp.get("/setup/state")
def setup_state():
    try:
        query("SELECT 1")
        conn_ok, conn_error = True, None
    except Exception as e:  # noqa: BLE001
        conn_ok, conn_error = False, db_error(e)
    have = present_now() if conn_ok else {g: set() for g, _ in GROUP_TITLES}
    steps = []
    for n, s in enumerate(SETUP_STEPS, start=1):  # the other steps belong to Load data on the Data tab
        failed = STEP_ERRORS.get(s["key"])
        steps.append({"n": n, "key": s["key"], "title": s["title"], "blurb": s["blurb"], "failed": failed,
                      "slow": s["slow"], "done": step_done(s, have) and not failed,
                      "missing": missing_needs(s, have), "sql": (s["sql"] or "").strip()})
    groups = []
    for group, title in GROUP_TITLES:
        names = [n for s in SETUP_STEPS for n in s["names"] if s["group"] == group]
        if names:
            groups.append({"title": title, "got": sum(n in have[group] for n in names), "total": len(names),
                           "chips": [{"name": n, "ok": n in have[group]} for n in names]})
    done = sum(s["done"] for s in steps)
    return reply({"ok": True, "conn_ok": conn_ok, "conn_error": conn_error, "steps": steps, "groups": groups,
                  "done": done, "total": len(steps), "setup_complete": conn_ok and done == len(steps)})


def one_step_job(job, key, api_key):
    step = STEP_BY_KEY[key]
    job.say(f"{step['title']}…")
    started = time.perf_counter()
    try:
        run_step_sql(step, api_key)
    except Exception as e:  # noqa: BLE001
        job.say(f"❌ {step['title']}: {error_text(e, api_key)}")
        return {"ok": False, "message": f"Failed: {error_text(e, api_key)}"}
    job.progress = 1.0
    job.say(f"✅ {step['title']} ({time.perf_counter() - started:.1f}s)")
    return {"ok": True, "message": f"{step['title']} done."}


@bp.post("/setup/step")
def setup_step():
    b = request.get_json()
    step, key = STEP_BY_KEY[b["key"]], (b.get("api_key") or "").strip() or None
    if step not in SETUP_STEPS:
        return reply({"ok": False, "error": "This step is done by Load data on the Data tab."})
    if step["key"] == "model" and not key:
        return reply({"ok": False, "error": "Enter your Claude API key first."})
    miss = missing_needs(step, present_now())
    if miss:
        return reply({"ok": False, "error": "Run these first: " + ", ".join(miss) + "."})
    if step["slow"]:  # the search pipeline embeds every filing, which takes minutes: run it as a background job
        return reply({"ok": True, "job": start_job(one_step_job, step["key"], key, key="filings-setup").id})
    try:
        run_step_sql(step, key)
    except Exception as e:  # noqa: BLE001
        return reply({"ok": False, "error": f"Failed: {error_text(e, key)}"})
    return reply({"ok": True, "message": f"Step {STEPS.index(step) + 1} done: {step['title']}."})


DOT_SECONDS = 3  # a slow step adds a dot to its line in the log this often, so you can see it is still working


def run_with_dots(job, text, step, api_key):
    """Run a step that takes minutes in a worker thread, and grow a line of dots after `text` in the log until it
    is done (like echo -ne "." in a shell loop). The thread keeps the database role of the request."""
    job.say(text + ".")
    line = len(job.lines) - 1
    with ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(contextvars.copy_context().run, run_step_sql, step, api_key)
        while True:
            try:
                fut.result(timeout=DOT_SECONDS)
                break
            except TimeoutError:
                job.lines[line] += "."
            # any other error is the step's own error: it propagates to the caller
    

def run_steps(job, api_key, steps, offset=0, total=None):
    """Run these steps in order. Each step deletes and recreates what it created before, then checks that the
    objects exist. A step whose earlier steps are not done is skipped, and the job says so. The log numbers the
    steps from offset + 1 out of total, so the build continues the numbering of Load data."""
    total = total or len(steps)
    ok = True
    for i, step in enumerate(steps):
        n = offset + i + 1
        job.progress = i / len(steps)
        miss = missing_needs(step, present_now())
        if miss:
            job.say(f"⚠️ Step {n}: {step['title']} skipped. First needs: {', '.join(miss)}.")
            ok = False
            continue
        started = time.perf_counter()
        try:
            if step["slow"]:
                run_with_dots(job, f"Step {n} of {total}: {step['title']}", step, api_key)
            else:
                job.say(f"Step {n} of {total}: {step['title']}…")
                run_step_sql(step, api_key)
        except Exception as e:  # noqa: BLE001
            job.say(f"❌ Step {n}: {step['title']}: {error_text(e, api_key)}")
            return {"ok": False, "message": f"Stopped at step {n}: {step['title']}."}
        found = step_done(step, present_now())
        ok = ok and found
        job.say(f"{'✅' if found else '⚠️'} Step {n}: {step['title']} ({time.perf_counter() - started:.1f}s)"
                + ("" if found else " ran, but the objects were not found afterwards"))
    job.progress = 1.0
    return {"ok": ok, "message": ""}


def setup_all_job(job, api_key):
    r = run_steps(job, api_key, SETUP_STEPS)
    r["message"] = ("Setup is complete. Now load the data on the Data tab." if r["ok"] else
                    r["message"] or "Some steps did not finish. See the log.")
    return r


def build_job(job):
    """Everything Load data builds on the loaded data: search pipeline, price reactions, metadata, knowledge base,
    AI Agent Tools and agent. The model and the item code lookup come from Setup, so they must exist already.
    Its steps are numbered on from the steps of Load data."""
    have = present_now()
    if MODEL_NAME not in have["model"] or "item_code_lookup" not in have["objects"]:
        return {"ok": False, "message": "Setup is not finished. Open the Setup tab and click Run first "
                                        "(it creates the Claude model, the schemas and the item code lookup)."}
    if not step_done(STEP_BY_KEY["data"], have):
        return {"ok": False, "message": "Nothing is loaded yet. Click Load data first."}
    r = run_steps(job, None, BUILD_STEPS, len(LOAD_STEPS), TOTAL_STEPS)
    r["message"] = ("The search index and the agent are ready. Open Explore or Ask." if r["ok"] else
                    r["message"] or "Some steps did not finish. See the log.")
    return r


@bp.post("/setup/all")
def setup_all():
    key = (request.get_json().get("api_key") or "").strip()
    if not key:
        return reply({"ok": False, "error": "Enter your Claude API key. Run recreates the model."})
    return reply({"ok": True, "job": start_job(setup_all_job, key, key="filings-setup").id})


@bp.post("/build")
def build():
    return reply({"ok": True, "job": start_job(build_job, key="filings-setup").id})
