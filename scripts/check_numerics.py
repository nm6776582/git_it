"""Analytical and metamorphic fixtures for the generic kernel; no model or task data."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from numerics import consistent_edge_load, nearest_node, quad_b, quad_stiffness, solve_model, structured_rectangle


def main():
    import numpy as np
    grid,cells=structured_rectangle(6,4,2)
    assert grid.shape==(12,2) and cells.shape==(6,4) and grid.dtype.kind=='f'
    load=np.zeros_like(grid); load[0]+=[.1,.2]
    assert grid[nearest_node(grid,[3,0])][0]==2
    chosen=nearest_node(grid,[3,0],grid_spacing=2)
    assert grid[chosen][0]==4
    assert nearest_node(grid+[10,-7],[13,-7],grid_spacing=2,grid_origin=[10,-7])==chosen
    xy=np.array([[0.,0.],[3.,0.],[4.,2.],[1.,2.]])
    k,d=quad_stiffness(xy,[700.,900.,110.])
    assert np.allclose(k,k.T,atol=1e-10)
    for rigid in (np.tile([1.,0.],4),np.tile([0.,1.],4),np.column_stack((-xy[:,1],xy[:,0])).ravel()):
        assert np.max(np.abs(k@rigid))<1e-10
    assert (np.linalg.eigvalsh(k)>1e-8).sum()==5
    a,b,c,e=.002,.003,-.001,.004
    u=np.column_stack((a*xy[:,0]+b*xy[:,1],c*xy[:,0]+e*xy[:,1])).ravel()
    for xi,eta in [(0,0),(-.4,.3),(.7,-.2)]:
        matrix,_=quad_b(xy,xi,eta)
        assert np.allclose(matrix@u,[a,e,b+c],atol=1e-12)
    expected_energy=.5*6*(700*a*a+900*e*e+110*(b+c)**2)
    assert np.isclose(.5*u@k@u,expected_energy,rtol=1e-12)
    try:quad_stiffness(xy[::-1],[700,900,110])
    except ValueError:pass
    else:raise AssertionError('Clockwise element accepted')
    edge=consistent_edge_load([[0,0],[3,0]],[1,2],[3,4])
    assert np.allclose(edge.sum(axis=0),[6,9])
    assert np.isclose(3*edge[1,1],15)
    signed=consistent_edge_load([[0,0],[3,0]],[1,2],[-3,-4])
    assert np.allclose(signed.sum(axis=0),[-3,-3])
    assert np.isclose(3*signed[1,1],-9)
    def bar_case(multiplier=1,units=1):
        return solve_model([[0,0],[3*units,0]],[],[1,1,1],
            loads=[[0,0],[12*multiplier,0]],bars=[{'id':'bar','nodes':[0,1],'EA':600}],
            springs=[{'id':'a','node':0,'direction':[1,0],'k':100/units},
                     {'id':'b','node':0,'direction':[1,0],'k':200/units}],prescribed={1:0,3:0})
    base=bar_case()
    assert np.allclose(base['displacements'][:,0],[.04,.10],rtol=1e-12)
    assert np.isclose(base['bar_forces'][0]['force'],12)
    assert np.allclose(base['equilibrium_force_residual'],[0,0],atol=1e-10)
    assert abs(base['equilibrium_moment_residual'])<1e-10
    assert np.isclose(base['strain_energy'],.6)
    doubled=bar_case(multiplier=1.7)
    assert np.allclose(doubled['displacements'],1.7*base['displacements'])
    assert np.isclose(doubled['strain_energy'],1.7**2*base['strain_energy'])
    inches=bar_case(units=12)
    assert np.allclose(inches['displacements']/12,base['displacements'])
    assert np.isclose(inches['bar_forces'][0]['force'],base['bar_forces'][0]['force'])
    print(json.dumps({'kind':'generic_linear_kernel_analytical_checks','passed':True,'model_calls':0,
        'checks':['rigid body modes','constant strain on skew quad','analytical strain energy',
                  'consistent edge resultant and moment','clockwise rejection','bar and summed directional springs',
                  'force/moment equilibrium','load scaling','foot/inch equivalence'],
        'benchmark_score':None}))


if __name__=='__main__':main()
