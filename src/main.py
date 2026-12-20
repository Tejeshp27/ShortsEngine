# Review streamer clips and inspect spending from the command line.

import argparse

from dotenv import load_dotenv

from src.dashboard.settings import channel_config
from src.review import run_review_queue
from src.storage.database import create_tables
from src.storage.reports import print_cost_report


def main(arguments=None):
    """Run a cost report or interactive clip review from optional command-line arguments."""
    parser = argparse.ArgumentParser(description="Review clips or show costs. Run src.clips to make clips.")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--review", action="store_true", help="Review drafted clips in one channel.")
    action.add_argument("--report", action="store_true", help="Show costs for one channel or all channels.")
    parser.add_argument("--channel", help="Clip channel name, e.g. twitch_clips")
    parser.add_argument("--dry-run", action="store_true", help="Read the report without creating tables.")
    args = parser.parse_args(arguments)
    if args.review and args.dry_run:
        parser.error("--review cannot be combined with --dry-run. No decisions were saved.")
    if args.review and not args.channel:
        parser.error("--review requires --channel")
    if args.channel:
        try:
            channel_config(args.channel)
        except ValueError as error:
            parser.error(str(error))
    load_dotenv()
    if not args.dry_run:
        create_tables()
    if args.report:
        print_cost_report(channel=args.channel)
    else:
        run_review_queue(args.channel)


if __name__ == "__main__":
    main()
