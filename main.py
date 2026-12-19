#REP CRAWLER
#MAIN FILE FOR CRAWLER

#imports
import os
import sqlite3
import asyncio
import random
from src.crawler import *
from src.startup import *
from src.parse import *
from src.output import *
from src.r2 import *
from pathlib import Path
from datetime import datetime
from types import SimpleNamespace
from validation import single_crawl_validation

#main function
async def main():
    #parse args
    args = setup_arg_parser()

    #set vars
    USER_AGENT = "REP_Research_Crawler"
    #Concurrency and timeout options to not overload ISP
    CONCURRENCY = 300
    LIMIT_PER_HOST = 1
    TIMEOUT = 15
    # optional test size, set to None for unlimited/full list
    MAX_DOMAINS = args.maxdomains or None
    #pull excluded domains from the file
    excluded_domains = load_excluded_domains()

    #skip options from args
    skip_crawl = False
    no_upload = False

    if args.resume:
        crawl_id = args.crawlid
    elif args.output:
        skip_crawl = True
        crawl_id = args.crawlid

    if args.noupload:
        no_upload = True

    #Vars sset, start setting up crawler
    print("Starting REP Crawler...")
    if args.autorun:
        print("Autorun enabled")
    print(f"User Agent: {USER_AGENT}")
    print(f"Concurrency: {CONCURRENCY}")
    print(f"Limit per host: {LIMIT_PER_HOST}")
    print(f"Socket connect/read timeout: {TIMEOUT} seconds")
    print(f"Maximum time per domain: {MAX_DOMAIN_CRAWL_SECONDS} seconds")
    print(f"Max domains to crawl: {MAX_DOMAINS if MAX_DOMAINS else 'Unlimited'}")
    print(f"Excluded domains: {len(excluded_domains)}")

    #Generate a unique crawl ID
    if not skip_crawl and not args.resume:
        print("Generating crawl ID...")
        crawl_id = datetime.now().strftime("%Y%m%d%H%M")

    #Set vars for unique crawl path and sub-directories
    print(f"Setting up directories for crawl ID: {crawl_id}")
    current_dir = Path.cwd()
    base_dir = current_dir / "data"
    crawl_dir = base_dir / crawl_id
    output_dir = crawl_dir / "output"

    if args.resume:
        if not crawl_dir.is_dir():
            raise FileNotFoundError(
                f"No saved crawl found at {crawl_dir}. "
                "Check --crawlid and the mounted data directory."
            )
        snapshots = sorted(crawl_dir.glob("tranco_list_*.csv"))
        if not snapshots:
            raise FileNotFoundError(
                f"No saved Tranco snapshot found in {crawl_dir}. "
                "Check --crawlid and the mounted data directory."
            )

    #Paths for the crawl databases and the main domains db
    master_domain_db_path = base_dir /"domains.sqlite"
    crawl_db_path = crawl_dir / "metadata.sqlite"
    parsed_db_path = crawl_dir / "parsed.sqlite"

    #Make folders to for sub directories if they don't exist
    print("Creating directory structure...")
    base_dir.mkdir(parents=True, exist_ok=True)
    crawl_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    #if new crawl
    if not skip_crawl and not args.resume:
        #Get TRANCO
        print("Downloading latest Tranco list...")
        TRANCO_FILE = download_latest_tranco_list(crawl_dir)
    elif args.resume:
        TRANCO_FILE = snapshots[-1]
    source_snapshot = (
        TRANCO_FILE.name
        if not skip_crawl else None
    )
    crawl_configuration = (
        {
            "user_agent": USER_AGENT,
            "concurrency": CONCURRENCY,
            "limit_per_host": LIMIT_PER_HOST,
            "socket_connect_timeout_seconds": TIMEOUT,
            "socket_read_timeout_seconds": TIMEOUT,
            "max_domain_crawl_seconds": MAX_DOMAIN_CRAWL_SECONDS,
            "max_domains": MAX_DOMAINS,
            "excluded_domain_count": len(excluded_domains),
            "resume": args.resume,
        }
        if not skip_crawl else None
    )

    #check if master database exists, if not create it
    print(f"Checking for master domain database at: {master_domain_db_path}")
    if not os.path.exists(master_domain_db_path):
        print(f"Master domain database not found at: {master_domain_db_path}. Creating...")
        create_domain_database(master_domain_db_path)
    else:
        print("Master domain database located.")
    master_conn = sqlite3.connect(master_domain_db_path)
    conn = None

    if not skip_crawl:
        #create crawl db file
        print(f"Creating crawl database at: {crawl_db_path}")
        conn = create_crawl_database(crawl_db_path)
        start_crawl(conn, crawl_id)

        #update main db file with names from the list
        print("Updating master domain database with new domains...")
        if not args.resume:
            prime_main_domain_db(
                master_conn,
                iter_tranco_domains(
                    TRANCO_FILE, MAX_DOMAINS, excluded_domains
                )
            )

    parsed_conn = create_parser_database(parsed_db_path)
    if args.resume:
        incomplete = count_incomplete_fetches(conn, crawl_id)
        if incomplete:
            print(f"Retaining {incomplete} incomplete fetch checkpoints.")

    print("Ready")

    # Execute the web crawl
    if not skip_crawl:
        completed = completed_ranks(conn, crawl_id)
        total_domains = 0
        completed_count = 0
        for rank, _domain in iter_tranco_domains(
            TRANCO_FILE, MAX_DOMAINS, excluded_domains
        ):
            total_domains += 1
            completed_count += rank in completed
        print(
            f"Crawl progress starts at {completed_count}/{total_domains} "
            "completed domains."
        )
        await main_crawl_func(
            args,
            (
                SimpleNamespace(Index=rank, domain=domain)
                for rank, domain in iter_pending_tranco_domains(
                    TRANCO_FILE, completed, MAX_DOMAINS, excluded_domains
                )
            ),
            USER_AGENT,
            TIMEOUT,
            CONCURRENCY,
            LIMIT_PER_HOST,
            conn,
            master_conn,
            parsed_conn,
            crawl_id,
            total_domains,
            completed_count
            )
        finish_crawl(conn, crawl_id)
        conn.close()
        conn = None

    master_conn.close()
    master_conn = None
    parsed_conn.close()
    parsed_conn = None

    # Output the parsed data to dataframes
    main_output_func(
        args,
        master_domain_db_path,
        parsed_db_path,
        crawl_id,
        crawl_db_path,
        output_dir
    )

    master_domains_csv_path = base_dir / "master_domains.csv"
    dump_master_domains_csv(master_domain_db_path, master_domains_csv_path)

    #generate validation sample
    validation_info = None
    if args.validate:
        validation_seed = random.SystemRandom().randrange(1_000_000)
        print(f"Generating crawl validation sample with seed {validation_seed}...")
        single_crawl_validation(
            validation_seed, 100, base_dir, crawl_id, upload=False
        )
        validation_info = {
            "generated": True,
            "seed": validation_seed,
            "requested_sample_size": 100,
        }

    validation_metadata_path = crawl_dir / "validation.txt"
    if not skip_crawl or not validation_metadata_path.exists():
        write_crawl_metadata(
            crawl_db_path,
            master_domain_db_path,
            crawl_dir,
            crawl_id,
            crawl_configuration,
            validation_info,
            source_snapshot,
        )

    #pack up the data and export
    if not no_upload:
        upload_crawl(crawl_id, base_dir)

    #finished
    print("Process complete. Exiting...")
    return

if __name__ == "__main__":
    asyncio.run(main())