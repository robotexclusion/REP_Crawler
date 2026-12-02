#Program for output sampling for verification  of results

import argparse
import asyncio
import csv
import random
import sqlite3
from pathlib import Path
from src.recall import *
from src.r2 import upload_data

#define the columns for the output sample
SAMPLE_COLUMNS = [
    "domain_name", "https_homepage_url",
    "crawl_id", "tranco_rank",
    "timestamp", "protocol", "status_code", "result", "exception",
    "index_content_type", "index_response_status", "index_last_exception",
    "index_error", "index_exception", "index_truncated", "has_robots",
    "redirect_count",
    "meta_tags_truncated", "robots_truncated",
    "response_time_ms", "bytes",
    "completed", "parse_errors", "lines", "comments", "blank_lines",
    "user_agents", "directives", "diagnostics", "meta_tags",
]


#func for arg parsing
def setup_arg_parser():
    parser = argparse.ArgumentParser(
        prog="REP Crawler Validation",
        description=("Generate reproducible samples for browser verification and crawl comparison."
        ),
        usage="python validation.py [options]",
    )
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument(
        "-s", "--single", metavar="CRAWL_ID",
        help="Generate a validation sample for one crawl.",
    )
    selection.add_argument(
        "-m", "--multiple", nargs="+", metavar="CRAWL_ID",
        help="Generate aligned samples for two or more crawls.",
    )
    selection.add_argument(
    "-r", "--recall", metavar="CRAWL_ID",
    help="Re-run a sample of a previous crawl.",
    )
    parser.add_argument(
        "-v", "--seedvalue", type=int,
        help="Seed for reproducible sampling. A random seed is used by default.",
    )
    parser.add_argument(
        "-n", "--numsamples", type=int, default=100,
        help="Number of domains to sample per run. Defaults to 100.",
    )
    parser.add_argument(
        "--data-dir", type=Path, default=Path.cwd() / "data",
        help="Root data directory. Defaults to ./data.",
    )
    return parser.parse_args()


def validate_sample_size(num_samples):
    if num_samples < 1:
        raise ValueError("--numsamples must be at least 1.")


def parse_crawl_ids(values):
    crawl_ids = []
    for value in values:
        crawl_ids.extend(part.strip() for part in value.split(","))
    crawl_ids = [crawl_id for crawl_id in crawl_ids if crawl_id]
    if len(crawl_ids) < 2:
        raise ValueError("--multiple requires at least two crawl IDs.")
    if len(set(crawl_ids)) != len(crawl_ids):
        raise ValueError("--multiple cannot contain duplicate crawl IDs.")
    return crawl_ids


def crawl_paths(base_dir, crawl_id):
    crawl_dir = Path(base_dir) / crawl_id
    paths = {
        "directory": crawl_dir,
        "crawl_db": crawl_dir / "metadata.sqlite",
        "parsed_db": crawl_dir / "parsed.sqlite",
    }
    missing = [
        path for path in paths.values()
        if path != crawl_dir and not path.is_file()
    ]
    if not crawl_dir.is_dir() or missing:
        missing_text = ", ".join(str(path) for path in missing)
        raise FileNotFoundError(
            f"Crawl {crawl_id} is missing required data: "
            f"{missing_text or crawl_dir}"
        )
    return paths


def connect_crawl(base_dir, crawl_id):
    paths = crawl_paths(base_dir, crawl_id)
    connection = sqlite3.connect(paths["crawl_db"])
    connection.row_factory = sqlite3.Row
    connection.execute(
        "ATTACH DATABASE ? AS master_domains",
        (str(Path(base_dir) / "domains.sqlite"),),
    )
    connection.execute(
        "ATTACH DATABASE ? AS parsed_data",
        (str(paths["parsed_db"]),),
    )
    return connection, paths["directory"]


def sample_indices(row_count, num_samples, seed_value):
    sample_size = min(num_samples, row_count)
    if sample_size == 0:
        return []
    return sorted(random.Random(seed_value).sample(range(row_count), sample_size))


def create_sample_table(connection, domains):
    connection.execute(
        "CREATE TEMP TABLE validation_sample "
        "(sample_index INTEGER PRIMARY KEY, domain_name TEXT UNIQUE NOT NULL)"
    )
    connection.executemany(
        "INSERT INTO validation_sample(sample_index, domain_name) VALUES (?, ?)",
        enumerate(domains),
    )


def ensure_validation_indexes(connection):
    indexes = (
        "CREATE INDEX IF NOT EXISTS "
        "idx_validation_fetches_domain_completed "
        "ON fetches(domain_id, completed)",
        "CREATE INDEX IF NOT EXISTS parsed_data."
        "idx_validation_groups_fetch_id ON groups(fetch_id)",
        "CREATE INDEX IF NOT EXISTS parsed_data."
        "idx_validation_user_agents_group_id ON user_agents(group_id)",
        "CREATE INDEX IF NOT EXISTS parsed_data."
        "idx_validation_directives_group_id ON directives(group_id)",
        "CREATE INDEX IF NOT EXISTS parsed_data."
        "idx_validation_diagnostics_fetch_id ON diagnostics(fetch_id)",
    )
    for statement in indexes:
        connection.execute(statement)


def available_domains(connection, crawl_id=None, require_robots=False):
    crawl_filter = "AND fetches.crawl_id = ?" if crawl_id is not None else ""
    parameters = (crawl_id,) if crawl_id is not None else ()
    robots_filter = "AND fetches.has_robots = 1" if require_robots else ""
    return [
        row[0]
        for row in connection.execute(
            f"""
            SELECT master_domains.master_domain_names.domain_name
            FROM fetches
            JOIN domains ON fetches.domain_id = domains.domain_id
            JOIN master_domains.master_domain_names ON
                domains.master_domain_id = master_domain_names.master_domain_id
            WHERE fetches.completed = 1
            {crawl_filter}
            {robots_filter}
            GROUP BY master_domains.master_domain_names.domain_name
            ORDER BY master_domains.master_domain_names.domain_name
            """,
            parameters,
        )
    ]


def common_domains(base_dir, crawl_ids):
    common = None
    for crawl_id in crawl_ids:
        print(
            "Finding completed domains with robots.txt results "
            f"in crawl {crawl_id}...",
            flush=True,
        )
        connection, _ = connect_crawl(base_dir, crawl_id)
        try:
            domains = set(
                available_domains(connection, crawl_id, require_robots=True)
            )
        finally:
            connection.close()

        if common is None:
            common = domains
        else:
            common.intersection_update(domains)

    return sorted(common) if common is not None else []


def fetch_sample_rows(connection, crawl_id=None):
    crawl_filter = "AND fetches.crawl_id = ?" if crawl_id is not None else ""
    parameters = (crawl_id,) if crawl_id is not None else ()
    query = f"""
        SELECT
            sample.sample_index,
            master_domains.master_domain_names.domain_name,
            fetches.crawl_id,
            fetches.tranco_rank,
            fetches.timestamp,
            fetches.protocol,
            fetches.status_code,
            fetches.result,
            fetches.exception,
            fetches.index_content_type,
            fetches.index_response_status,
            fetches.index_last_exception,
            fetches.index_error,
            fetches.index_exception,
            fetches.index_truncated,
            fetches.has_robots,
            fetches.redirect_count,
            fetches.response_time_ms,
            fetches.bytes,
            fetches.truncated AS robots_truncated,
            fetches.meta_tags_truncated,
            fetches.completed,
            parsed_data.files.parse_errors,
            parsed_data.files.lines,
            parsed_data.files.comments,
            parsed_data.files.blank_lines,
            (
                SELECT group_concat(user_agents.user_agent, ' | ')
                FROM parsed_data.groups
                JOIN parsed_data.user_agents USING (group_id)
                WHERE parsed_data.groups.fetch_id = fetches.fetch_id
            ) AS user_agents,
            (
                SELECT group_concat(
                    directives.directive || ': ' || directives.value,
                    ' | '
                )
                FROM parsed_data.groups
                JOIN parsed_data.directives USING (group_id)
                WHERE parsed_data.groups.fetch_id = fetches.fetch_id
            ) AS directives,
            (
                SELECT group_concat(
                    diagnostics.diagnostic_code || ' (' || diagnostics.severity
                    || ', line ' || COALESCE(diagnostics.line_number, '?')
                    || '): ' || COALESCE(diagnostics.raw, '') || ' - '
                    || diagnostics.message,
                    ' | '
                )
                FROM parsed_data.diagnostics
                WHERE parsed_data.diagnostics.fetch_id = fetches.fetch_id
            ) AS diagnostics,
            fetches.meta_tags
        FROM validation_sample AS sample
        JOIN master_domains.master_domain_names ON
            master_domains.master_domain_names.domain_name = sample.domain_name
        JOIN domains ON
            domains.master_domain_id = master_domain_names.master_domain_id
        JOIN fetches ON fetches.domain_id = domains.domain_id
            AND fetches.completed = 1
            {crawl_filter}
        LEFT JOIN parsed_data.files ON
            parsed_data.files.fetch_id = fetches.fetch_id
        ORDER BY sample.sample_index
    """
    rows = []
    for row in connection.execute(query, parameters):
        item = dict(row)
        item["https_homepage_url"] = f"https://{item['domain_name']}"
        rows.append(item)
    return rows


def write_sample(rows, output_path):
    with output_path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(
            output, fieldnames=SAMPLE_COLUMNS, extrasaction="ignore"
        )
        writer.writeheader()
        writer.writerows(rows)


def upload_validation_file(output_path):
    output_path = Path(output_path)
    upload_data(output_path, f"validation/{output_path.name}")


def sample_crawl(base_dir, crawl_id, domains, output_name):
    connection, crawl_dir = connect_crawl(base_dir, crawl_id)
    try:
        print(f"Preparing validation indexes for crawl {crawl_id}...", flush=True)
        ensure_validation_indexes(connection)
        create_sample_table(connection, domains)
        rows = fetch_sample_rows(connection, crawl_id)
        output_path = crawl_dir / output_name
        write_sample(rows, output_path)
        return rows, output_path
    finally:
        connection.close()

#single crawl validation generation
def single_crawl_validation(
    seed_value, num_samples, base_dir, crawl_id, upload=True
):
    connection, _ = connect_crawl(base_dir, crawl_id)
    try:
        available = available_domains(connection, crawl_id)
    finally:
        connection.close()

    indices = sample_indices(len(available), num_samples, seed_value)
    domains = [available[index] for index in indices]
    rows, output_path = sample_crawl(
        base_dir, crawl_id, domains,
        f"validation_sample_{crawl_id}_seed_{seed_value}.csv"
    )
    print(f"Saved {len(rows)} domains to {output_path}")
    if upload:
        upload_validation_file(output_path)
    return output_path

#check if the results from the first crawl match the second one
def write_comparison(rows_by_crawl, domains, output_path):
    compared_fields = [
        field for field in SAMPLE_COLUMNS
        if field not in {"domain_name", "https_homepage_url"}
    ]
    fields = ["domain_name", "https_homepage_url"]
    fields.extend(
        f"{crawl_id}_{field}"
        for field in compared_fields
        for crawl_id in rows_by_crawl
    )

    indexed = {
        crawl_id: {row["domain_name"]: row for row in rows}
        for crawl_id, rows in rows_by_crawl.items()
    }
    first_crawl = next(iter(indexed))
    with output_path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        for domain in domains:
            first = indexed[first_crawl][domain]
            record = {
                "domain_name": domain,
                "https_homepage_url": first["https_homepage_url"],
            }
            for field in compared_fields:
                for crawl_id, crawl_rows in indexed.items():
                    record[f"{crawl_id}_{field}"] = crawl_rows[domain].get(
                        field
                    )
            writer.writerow(record)


#validation for multiple crawls
def multiple_crawl_validation(seed_value, num_samples, base_dir, crawl_ids):
    print(
        "Finding domains with completed robots.txt results in all "
        f"{len(crawl_ids)} crawls...",
        flush=True,
    )
    domains = common_domains(base_dir, crawl_ids)
    print(f"Found {len(domains)} common completed domains.", flush=True)
    indices = sample_indices(len(domains), num_samples, seed_value)
    selected_domains = [domains[index] for index in indices]
    rows_by_crawl = {}

    for crawl_id in crawl_ids:
        rows, output_path = sample_crawl(
            base_dir,
            crawl_id,
            selected_domains,
            f"validation_sample_{crawl_id}_seed_{seed_value}.csv",
        )
        rows_by_crawl[crawl_id] = rows
        print(f"Saved {len(rows)} domains to {output_path}")
        upload_validation_file(output_path)

    comparison_path = Path(base_dir) / (
        "validation_comparison_"
        + "_".join(crawl_ids)
        + f"_seed_{seed_value}.csv"
    )
    write_comparison(rows_by_crawl, selected_domains, comparison_path)
    print(f"Saved crawl comparison to {comparison_path}")
    upload_validation_file(comparison_path)
    return comparison_path

#validation by running crawl again
async def recall_validation(seed_value, num_samples, base_dir, crawl_id):
    print(
        f"Re-running validation sample for crawl {crawl_id}...",
        flush=True,
    )


    connection, _ = connect_crawl(base_dir, crawl_id)
    try:
        ensure_validation_indexes(connection)
        recalled_domains = [
            (row[0], row[1])
            for row in connection.execute(
                """
                SELECT fetches.tranco_rank,
                       master_domains.master_domain_names.domain_name
                FROM fetches
                JOIN domains ON fetches.domain_id = domains.domain_id
                JOIN master_domains.master_domain_names ON
                    domains.master_domain_id =
                    master_domain_names.master_domain_id
                WHERE fetches.crawl_id = ?
                  AND fetches.completed = 1
                GROUP BY master_domains.master_domain_names.domain_name
                ORDER BY master_domains.master_domain_names.domain_name
                """,
                (crawl_id,),
            )
        ]
    finally:
        connection.close()

    if not recalled_domains:
        print("No completed domains available for recall.")
        return None

    indices = sample_indices(len(recalled_domains), num_samples, seed_value)
    domain_list = [recalled_domains[index] for index in indices]

    print(
        f"Selected {len(domain_list)} domains from crawl {crawl_id}."
    )
    await recall(domain_list, len(domain_list), seed_value)
    return domain_list


#main func
async def main():
    args = setup_arg_parser()
    validate_sample_size(args.numsamples)
    seed_value = (
        args.seedvalue
        if args.seedvalue is not None
        else random.SystemRandom().randrange(1_000_000)
    )
    print(f"Random seed value: {seed_value}")
    print(f"Number of samples: {args.numsamples}")

    if args.single:
        single_crawl_validation(
            seed_value, args.numsamples, args.data_dir, args.single
        )
    elif args.recall:
        await recall_validation(
            seed_value, args.numsamples, args.data_dir, args.recall
        )
    else:
        crawl_ids = parse_crawl_ids(args.multiple)
        multiple_crawl_validation(
            seed_value, args.numsamples, args.data_dir, crawl_ids
        )

#run
if __name__ == "__main__":
    asyncio.run(main())
