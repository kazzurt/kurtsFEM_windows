"""Shared, loss-conscious CalculiX STA reader for runners and result consumers."""
import math
from pathlib import Path


def parse_sta(path):
    path=Path(path)
    if not path.is_file():return []
    rows=[]
    for line in path.read_text(errors='replace').splitlines():
        tokens=line.split()
        if len(tokens)<7:continue
        step,increment,attempt,iterations=tokens[:4]
        unconverged=attempt[-1:].upper()=='U';attempt=attempt.rstrip('Uu')
        if not all(v.isdigit() for v in (step,increment,attempt,iterations)):continue
        try:times=[float(v.replace('D','E').replace('d','e')) for v in tokens[4:7]]
        except ValueError:continue
        rows.append({'step':int(step),'increment':int(increment),'attempt':int(attempt),
            'iterations':int(iterations),'total_time':times[0],'step_time':times[1],'increment_time':times[2],
            'converged':not unconverged and all(math.isfinite(v) for v in times)})
    return rows
