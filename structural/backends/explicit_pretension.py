"""Explicit displacement jump for a synthetic uniaxial bar."""
from __future__ import annotations
from pathlib import Path
import json


def convert_bar_fixture(native_deck: str | Path, destination: str | Path):
    """Convert only the generated bar fixture with an X-normal cut."""
    native_deck=Path(native_deck)
    destination=Path(destination)
    destination.mkdir(parents=True,exist_ok=False)
    raw=native_deck.read_text().splitlines()
    source=[]
    expected=0
    pending=[]
    for line in raw:
        if line.startswith("*"):
            if pending:
                raise ValueError("Incomplete element connectivity")
            expected=int(line.split("TYPE=C3D")[-1].split(",")[0]) if line.startswith("*ELEMENT,TYPE=C3D") else 0
            source.append(line)
        elif expected:
            pending.extend(v.strip() for v in line.split(",") if v.strip())
            if len(pending)==expected+1:
                source.append(",".join(pending))
                pending=[]
            elif len(pending)>expected+1:
                raise ValueError("Unexpected element connectivity length")
        else:
            source.append(line)
    nodes={}
    elements={}
    groups={}
    mode=None
    group=None
    cut=[]
    reference=None
    for line in source:
        if line.startswith("*"):
            mode="node" if line=="*NODE" or line.startswith("*NODE,") else "element" if line.startswith("*ELEMENT,") else "cut" if line=="*SURFACE,NAME=CUT" else None
            if mode=="element":
                group=line.split("ELSET=")[-1]
                groups.setdefault(group,[])
            if line.startswith("*PRE-TENSION SECTION"):
                reference=int(line.split("NODE=")[-1])
        elif mode=="node":
            tokens=line.split(",")
            nodes[int(tokens[0])]=tuple(map(float,tokens[1:4]))
        elif mode=="element":
            tokens=list(map(int,line.split(",")))
            elements[tokens[0]]=tokens[1:]
            groups[group].append(tokens[0])
        elif mode=="cut":
            e,f=line.split(",")
            cut.append((int(e),int(f[1:])))
    if reference is None:
        raise ValueError("Native pretension definition not found")
    cut_nodes={n for e,f in cut for n in elements[e] if abs(nodes[n][0])<1e-7}
    duplicates={n:max(nodes)+1+i for i,n in enumerate(sorted(cut_nodes))}
    head_elements={e for e in groups["BAR"] if sum(nodes[n][0] for n in elements[e][:8])/8<0}
    for e in head_elements:
        elements[e]=[duplicates.get(n,n) for n in elements[e]]
    result=[]
    mode=None
    skip_normal=False
    inserted=False
    for line in source:
        if skip_normal:
            skip_normal=False
            continue
        if line.startswith("*PRE-TENSION SECTION"):
            skip_normal=True
            continue
        if line.startswith("*"):
            if not inserted and line.startswith("*ELEMENT"):
                result += ["*NODE,NSET=EXPLICIT_CUT_HEAD"]+[f"{duplicates[n]},"+",".join(f"{v:.12g}" for v in nodes[n]) for n in sorted(cut_nodes)]
                for n,clone in duplicates.items():
                    result += ["*EQUATION","3",f"{clone},1,1.,{n},1,-1.,{reference},1,-1.","*EQUATION","2",f"{clone},2,1.,{n},2,-1.","*EQUATION","2",f"{clone},3,1.,{n},3,-1."]
                inserted=True
            mode="element" if line.startswith("*ELEMENT,") else None
            result.append(line)
        elif mode=="element":
            eid=int(line.split(",")[0])
            connectivity=elements[eid]
            if len(connectivity)>15:
                result += [f"{eid},"+",".join(map(str,connectivity[:15]))+",",",".join(map(str,connectivity[15:]))]
            else:
                result.append(f"{eid},"+",".join(map(str,connectivity)))
        else:
            result.append(line)
    output=destination/"pretension_bar.inp"
    output.write_text("\n".join(result)+"\n",encoding="ascii")
    manifest=json.loads((native_deck.parent/"mesh-manifest.json").read_text())
    manifest.update(pretension_formulation="explicit paired-node displacement jump; scalar reference conjugate force",
                    head_side_cut_nodes=len(duplicates),head_side_elements=len(head_elements),
                    duplicates=duplicates,source_native_deck=str(native_deck.resolve()))
    (destination/"mesh-manifest.json").write_text(json.dumps(manifest,indent=2))
    return output
