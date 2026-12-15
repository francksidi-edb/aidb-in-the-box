"""The demo apps (Converse, Customs Document Validation, Token Boss, SEC 8-K Filings) as Flask blueprints.
Each has a JSON API under /api/<app>/; the pages are in static/apps.js."""


def register(app):
    from . import common, converse, validation, tokenboss, filings
    for m in (common, converse, validation, tokenboss, filings):
        app.register_blueprint(m.bp)
