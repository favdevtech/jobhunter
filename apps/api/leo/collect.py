"""Collect one or all active sources now, from the command line.

Usage: python -m leo.collect (--source PROVIDER/BOARD | --all)

This contacts the provider's public API. Run it only for boards you are permitted to
collect from.
"""

from __future__ import annotations

import argparse
import json

from sqlalchemy import select

from leo.collection import collect_source
from leo.db import get_sessionmaker
from leo.models import CompanySource
from leo.sources.registry import SUPPORTED_PROVIDERS


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--source", help="provider/board, for example greenhouse/acme")
    group.add_argument("--all", action="store_true", help="every active source")
    args = parser.parse_args()

    with get_sessionmaker()() as session:
        query = select(CompanySource).where(
            CompanySource.is_active.is_(True),
            CompanySource.provider.in_(SUPPORTED_PROVIDERS),
        )
        if args.source:
            provider, _, board = args.source.partition("/")
            query = query.where(
                CompanySource.provider == provider, CompanySource.board_identifier == board
            )
        sources = session.scalars(query).all()
        if not sources:
            raise SystemExit("No matching active source. Import employers first.")
        for source in sources:
            outcome = collect_source(session, source.id)
            session.commit()
            print(
                json.dumps(
                    {
                        "source": f"{source.provider}/{source.board_identifier}",
                        "status": outcome.status,
                        "seen": outcome.records_seen,
                        "created": outcome.created,
                        "updated": outcome.updated,
                        "rejected": outcome.rejected,
                        "warnings": outcome.warnings[:5],
                        "error": str(outcome.error) if outcome.error else None,
                    }
                )
            )


if __name__ == "__main__":
    main()
