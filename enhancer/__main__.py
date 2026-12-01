import argparse
import json
import logging
import sys
from datetime import datetime, timezone

from . import pipeline, service


def _iso(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="enhancer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="listen to Immich and process bursts as they arrive")
    sub.add_parser("once", help="process every ready burst once, then exit")
    sub.add_parser("status", help="show processed bursts")
    r = sub.add_parser("reprocess", help="redo the enhanced and upscaled outputs of bursts already done")
    r.add_argument("--since", type=_iso, help="only bursts taken at or after this ISO time (UTC if no zone)")
    r.add_argument("--force", action="store_true", help="redo bursts whose A already comes from the current DENOISE")
    r.add_argument("bursts", nargs="*", help="burst names like PhoneOS-20261201-085751 (default: all done bursts)")
    p = sub.add_parser("enhance", help="merge + develop local DNG frames")
    p.add_argument("frames", nargs="+")
    p.add_argument("--out", default=".")
    p.add_argument("--name", default="burst")
    p.add_argument("--denoise", choices=pipeline.DENOISE_MODES, default=None)
    args = ap.parse_args(argv)

    cfg = service.Config.from_env()
    if args.cmd == "serve":
        service.serve(cfg)
    elif args.cmd == "once":
        if not cfg.api_key:
            logging.info("waiting for IMMICH_API_KEY")
            return 0
        print(json.dumps(service.Service(cfg).run_once(), indent=2))
    elif args.cmd == "reprocess":
        if not cfg.api_key:
            logging.error("IMMICH_API_KEY is not set")
            return 1
        print(json.dumps(service.Service(cfg).reprocess(args.bursts, args.since, args.force), indent=2))
    elif args.cmd == "status":
        for row in service.State(cfg.data_dir / "state.sqlite").rows():
            print(*row, sep="\t")
    elif args.cmd == "enhance":
        jpg, dng, report = pipeline.enhance(args.frames, args.out, args.name, denoise_mode=args.denoise or cfg.denoise)
        print(json.dumps({"jpeg": str(jpg), "dng": str(dng), **{k: v for k, v in report.items() if k != "sharpness"}},
                         indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
