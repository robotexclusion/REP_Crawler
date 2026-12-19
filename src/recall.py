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


#main recall function
async def recall(Domain_List, max_domains, seed_value):
    Domain_List = list(Domain_List)

    #set vars
    USER_AGENT = "REP_Research_Crawler"
    #Concurrency and timeout options to not overload ISP
    CONCURRENCY = 300
    LIMIT_PER_HOST = 1
    TIMEOUT = 15
    MAX_DOMAINS = max_domains
    crawl_args = SimpleNamespace(autorun=True)

    print("Starting REP Crawler...")
    print(f"User Agent: {USER_AGENT}")
    print(f"Concurrency: {CONCURRENCY}")
    print(f"Limit per host: {LIMIT_PER_HOST}")
    print(f"Socket connect/read timeout: {TIMEOUT} seconds")
    print(f"Maximum time per domain: {MAX_DOMAIN_CRAWL_SECONDS} seconds")
    print(f"Max domains to crawl: {MAX_DOMAINS}")

    #Generate a unique crawl ID
    print("Generating crawl ID...")
    crawl_id = datetime.now().strftime("%Y%m%d%H%M")

    #Set vars for unique crawl path and sub-directories
    print(f"Setting up directories for crawl ID: {crawl_id}")
    current_dir = Path.cwd()
    base_dir = current_dir / "data"
    crawl_dir = base_dir / crawl_id
    output_dir = crawl_dir / "output"

    #Paths for the crawl databases and the main domains db
    master_domain_db_path = base_dir /"domains.sqlite"
    crawl_db_path = crawl_dir / "metadata.sqlite"
    parsed_db_path = crawl_dir / "parsed.sqlite"

    #Make folders to for sub directories if they don't exist
    print("Creating directory structure...")
    base_dir.mkdir(parents=True, exist_ok=True)
    crawl_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)


    #check if master database exists, if not create it
    print(f"Checking for master domain database at: {master_domain_db_path}")
    if not os.path.exists(master_domain_db_path):
        print(f"Master domain database not found at: {master_domain_db_path}. Creating...")
        create_domain_database(master_domain_db_path)
    else:
        print("Master domain database located.")
    master_conn = sqlite3.connect(master_domain_db_path)
    conn = None


        #create crawl db file
    print(f"Creating crawl database at: {crawl_db_path}")
    conn = create_crawl_database(crawl_db_path)
    start_crawl(conn, crawl_id)

    #update main db file with names from the list
    print("Updating master domain database with new domains...")

    prime_main_domain_db(
        master_conn,
        Domain_List,
    )
    parsed_conn = create_parser_database(parsed_db_path)
    print("Ready")

    # Execute the web crawl
    completed = completed_ranks(conn, crawl_id)
    total_domains = 0
    completed_count = 0
    for rank, _domain in Domain_List:
        total_domains += 1
        completed_count += rank in completed
    print(
        f"Crawl progress starts at {completed_count}/{total_domains} "
        "completed domains."
    )
    await main_crawl_func(
        crawl_args,
        (
            SimpleNamespace(Index=rank, domain=domain)
            for rank, domain in Domain_List
            if rank not in completed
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
        crawl_args,
        master_domain_db_path,
        parsed_db_path,
        crawl_id,
        crawl_db_path,
        output_dir
    )

    master_domains_csv_path = base_dir / "master_domains.csv"
    dump_master_domains_csv(master_domain_db_path, master_domains_csv_path)

    #write validation seed info
    with (base_dir / f"validation_seed_{seed_value}.txt").open("w") as f:
        f.write(f"Validation seed value: {seed_value}\n")
        f.write(f"Validation sample size: {len(Domain_List)}\n")

    write_crawl_metadata(
        crawl_db_path,
        master_domain_db_path,
        crawl_dir,
        crawl_id,
        {
            "user_agent": USER_AGENT,
            "concurrency": CONCURRENCY,
            "limit_per_host": LIMIT_PER_HOST,
            "socket_connect_timeout_seconds": TIMEOUT,
            "socket_read_timeout_seconds": TIMEOUT,
            "max_domain_crawl_seconds": MAX_DOMAIN_CRAWL_SECONDS,
            "max_domains": MAX_DOMAINS,
            "excluded_domain_count": 0,
            "crawl_type": "validation_recall",
        },
        {
            "generated": True,
            "seed": seed_value,
            "sample_size": len(Domain_List),
        },
    )

    #pack up the data and export
    upload_crawl(crawl_id, base_dir)

    #finished
    print("Process complete. Exiting...")
    return
