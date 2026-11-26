"""python -m ember spend | external <usd> <note> | reconcile <meta-usd> <note> | export [out] [redaction-file]"""

import sys

from . import client, export

if __name__ == "__main__":
    args = sys.argv[1:]
    try:
        if args[:1] == ["spend"]:
            print(
                f"spent ${client.spent():.4f} of ${client.cap_usd():.2f} cap ({client.LEDGER})"
            )
        elif args[:1] == ["external"] and len(args) >= 3:
            usd = client.add_external(args[1], " ".join(args[2:]))
            print(f"recorded ${usd:.4f}; spent ${client.spent():.4f}")
        elif args[:1] == ["reconcile"] and len(args) >= 3:
            total = client.add_reconcile(args[1], " ".join(args[2:]))
            print(f"reconciled: Meta ${float(args[1]):.4f}, ledger ${total:.4f}")
        elif args[:1] == ["export"]:
            private = client.DEFAULT_LEDGER.parent
            export.main(
                args[1] if len(args) > 1 else private / "trace-export.json",
                args[2] if len(args) > 2 else private / "redact.txt",
            )
        else:
            sys.exit(__doc__)
    except client.BudgetError as e:
        sys.exit(f"ember: {e}")
