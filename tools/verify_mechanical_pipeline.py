"""Synthetic solid and beam benchmarks with independent analytical targets."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def beam_benchmarks(output):
    import numpy as np
    from structural.beam_element import local_stiffness,solve_linear_system
    E,G,A,Iy,Iz,J,L,P=200000.,77000.,500.,150000.,200000.,300000.,2000.,1000.
    rows=[]
    for spring in (None,2.5e7):
        for count in (1,2,4):
            points=np.column_stack((np.linspace(0,L,count+1),np.zeros((count+1,2))))
            K=np.zeros((6*(count+1),6*(count+1)));f=np.zeros(len(K));f[-5]=P
            for i in range(count):
                ids=np.arange(6*i,6*i+12);K[np.ix_(ids,ids)]+=local_stiffness(E,G,A,Iy,Iz,J,L/count)
            fixed=list(range(6)) if spring is None else list(range(5))
            if spring is not None:K[5,5]+=spring
            started=time.perf_counter();u,r=solve_linear_system(K,f,fixed);elapsed=time.perf_counter()-started
            target=P*L**3/(3*E*Iz)+(P*L**2/spring if spring else 0.)
            error=abs(u[-5]/target-1.)
            name=f"beam-{'fixed' if spring is None else 'spring'}-{count}-elements"
            evidence=output/(name+'.npz')
            np.savez_compressed(evidence,points=points,stiffness=K,forces=f,displacements=u,reactions=r,fixed_dofs=fixed,
                                elements=np.column_stack((np.arange(count),np.arange(1,count+1))))
            rows.append({'name':name,'elements':count,'nodes':count+1,'dofs':len(K),'length_mm':L,
                'element_length_mm':L/count,'E_MPa':E,'G_MPa':G,'A_mm2':A,'Iy_mm4':Iy,'Iz_mm4':Iz,'J_mm4':J,
                'tip_force_N':P,'root_spring_Nmm_per_rad':spring,'tip_displacement_mm':float(u[-5]),
                'analytical_displacement_mm':target,'relative_error':float(error),'acceptance_relative_tolerance':1e-9,
                'accepted':bool(error<1e-9),'elapsed_s':elapsed,'evidence':evidence.name,
                'evidence_sha256':hashlib.sha256(evidence.read_bytes()).hexdigest()})
    return rows


def main():
    from structural.execution import require_compute_host,source_revision
    from structural.backends.calculix import CalculixRunner
    from structural.fixtures import tension_deck,bending_deck,contact_deck,evaluate
    from structural.backends.verify_explicit_pretension import verify
    identity=require_compute_host()
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True,type=Path);args=parser.parse_args()
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    summary={'execution':identity,'source_revision':source_revision(),'scope':'Numerical fixtures only; no hardware adequacy assessed',
             'solid_fixtures':{},'beam_benchmarks':[]}
    (output/'benchmark-contract.json').write_text(json.dumps({'beam_relative_tolerance':1e-9,
        'solid_tolerances':'Native analytical-targets.json written before each solve',
        'beam_response':'Tip displacement for a prismatic Euler-Bernoulli member with transverse tip load',
        'excluded_claims':['local connection stress','hardware capacity','physical validation','nonlinear stability']},indent=2))
    for name,factory in (('tension',tension_deck),('bending',bending_deck),('contact',contact_deck),('contact_stiffer',lambda:contact_deck(2e7))):
        case=output/name;case.mkdir();text,target=factory();deck=case/(name+'.inp');deck.write_text(text,encoding='ascii')
        (case/'analytical-targets.json').write_text(json.dumps(target,indent=2))
        run=CalculixRunner(threads=2).run(deck,expected_steps=1,timeout_s=120)
        summary['solid_fixtures'][name]=evaluate(name,run,target)
        (case/'verification.json').write_text(json.dumps(summary['solid_fixtures'][name],indent=2))
    summary['solid_fixtures']['explicit_pretension']=verify(output/'explicit-pretension')
    summary['beam_benchmarks']=beam_benchmarks(output)
    summary['all_passed']=all(v['accepted'] for v in summary['solid_fixtures'].values()) and all(r['accepted'] for r in summary['beam_benchmarks'])
    (output/'verification-summary.json').write_text(json.dumps(summary,indent=2))
    print(json.dumps({'all_passed':summary['all_passed'],'solid_fixtures':len(summary['solid_fixtures']),
        'beam_benchmarks':len(summary['beam_benchmarks']),'output':str(output)},indent=2))
    return 0 if summary['all_passed'] else 1


if __name__=='__main__':raise SystemExit(main())
