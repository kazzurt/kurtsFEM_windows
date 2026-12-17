"""Euler–Bernoulli frame element, N, mm and MPa."""
from __future__ import annotations
import numpy as np


def local_stiffness(E, G, A, Iy, Iz, J, length):
    values=np.asarray([E,G,A,Iy,Iz,J,length],dtype=float)
    if not np.isfinite(values).all() or np.any(values<=0):
        raise ValueError('All elastic, section and length inputs must be finite and positive')
    L=float(length); k=np.zeros((12,12))
    for ids,scale in (([0,6],E*A/L),([3,9],G*J/L)):
        k[np.ix_(ids,ids)]+=scale*np.array([[1.,-1.],[-1.,1.]])
    bending=np.array([[12,6*L,-12,6*L],[6*L,4*L*L,-6*L,2*L*L],
                      [-12,-6*L,12,-6*L],[6*L,2*L*L,-6*L,4*L*L]])
    ids=[1,5,7,11];k[np.ix_(ids,ids)]+=E*Iz/L**3*bending
    signs=np.array([1.,-1.,1.,-1.]);ids=[2,4,8,10]
    k[np.ix_(ids,ids)]+=E*Iy/L**3*bending*signs[:,None]*signs[None,:]
    return k


def global_transform(start,end,reference=None):
    start,end=np.asarray(start,dtype=float),np.asarray(end,dtype=float)
    if start.shape!=(3,) or end.shape!=(3,) or not np.isfinite([start,end]).all():
        raise ValueError('Endpoints must be finite 3D coordinates')
    delta=end-start; length=np.linalg.norm(delta)
    if length<=0:raise ValueError('Beam length must be positive')
    x=delta/length
    ref=np.array([0.,0.,1.]) if reference is None else np.asarray(reference,dtype=float)
    if reference is None and abs(x@ref)>.95:ref=np.array([0.,1.,0.])
    if ref.shape!=(3,) or not np.isfinite(ref).all():raise ValueError('Invalid section reference direction')
    y=np.cross(ref,x)
    if np.linalg.norm(y)<1e-12:raise ValueError('Section reference must not be parallel to the member')
    y/=np.linalg.norm(y);z=np.cross(x,y);R=np.array([x,y,z]);T=np.kron(np.eye(4),R)
    return R,T


def solve_linear_system(stiffness,forces,fixed_dofs):
    """Linear elastic solve, admitted by the execution policy; reaction residuals are not mesh convergence."""
    from .execution import require_compute_host
    require_compute_host()
    K=np.asarray(stiffness,dtype=float);f=np.asarray(forces,dtype=float)
    if K.shape!=(len(f),len(f)) or f.ndim!=1 or not np.isfinite(K).all() or not np.isfinite(f).all():
        raise ValueError('Finite square stiffness and matching load vector required')
    if not np.allclose(K,K.T,rtol=1e-12,atol=1e-12):raise ValueError('Stiffness must be symmetric')
    fixed=np.asarray(fixed_dofs,dtype=int)
    if len(np.unique(fixed))!=len(fixed) or np.any(fixed<0) or np.any(fixed>=len(f)):
        raise ValueError('Fixed DOFs must be unique valid indices')
    free=np.setdiff1d(np.arange(len(f)),fixed);u=np.zeros_like(f)
    u[free]=np.linalg.solve(K[np.ix_(free,free)],f[free])
    return u,K@u-f


def force_to_newtons(value,unit):
    """Explicit force units at comparison boundaries; no inferred N/lbf conversion."""
    if unit not in ('N','lbf'):raise ValueError('Supported force units: N, lbf')
    if not np.isfinite(value):raise ValueError('Force must be finite')
    return float(value)*(1. if unit=='N' else 4.4482216152605)
