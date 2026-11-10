"""Resume the explicit EJA entry comparison, preserving every intermediate run."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

import eja_solver as solver


def main():
    folder = Path(sys.argv[1]).resolve()
    request = folder/'solver-request.json'
    ledger = folder/'experiment-stages.json'
    rows = solver.read(ledger) if ledger.exists() else []
    for mode in ['COST', 'LENGTH']:
        for phase in ['screen', 'refine', 'replay']:
            if phase == 'screen' and (folder/'solve/screens'/mode/'ledger.json').exists():
                continue
            if phase == 'refine' and (folder/'solve/refinements'/mode).exists():
                continue
            if phase == 'replay' and (folder/'solve/delivery'/mode/'selection.json').exists():
                continue
            log = folder/(mode+'-'+phase+'-driver.log')
            start = time.perf_counter()
            started = datetime.now(timezone.utc).isoformat()
            with log.open('w', encoding='utf8') as stream:
                result = subprocess.run([sys.executable, str(Path(solver.__file__).resolve()), phase, str(request), mode],
                                        stdout=stream, stderr=subprocess.STDOUT)
            row = dict(mode=mode, phase=phase, status='PASS' if result.returncode == 0 else 'FAIL',
                       seconds=time.perf_counter()-start, started_utc=started,
                       finished_utc=datetime.now(timezone.utc).isoformat(), log=str(log))
            rows.append(row); solver.dump(ledger, rows)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if result.returncode:
                print(log.read_text('utf8')[-3000:], flush=True)
                return result.returncode
        account = solver.read(folder/'solve/delivery'/mode/'accounting.json')
        print(json.dumps(dict(mode=mode, accounting=account), ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
