"""Install a task-independent numerical library across the container boundary."""
from pathlib import Path
import base64
import hashlib
import json

from document_tools import python_command


API = '''Import numerics from the installed directory in task-local Python scripts.
Use one consistent force/length system; no unit conversions are implicit.
Loads and densities are signed components in the coordinate XY basis. Direction
vectors use that same basis. No inward/outward normal conversion is implicit.
structured_rectangle(width,height,spacing): nodes Nx2, CCW quads Mx4.
nearest_node(nodes,point,grid_spacing=None,grid_origin=(0,0)): Euclidean nearest;
optional regular-grid nearest-even tie convention must be recorded as an assumption.
consistent_edge_load(two_xy,density_start,density_end=None): 2x2 nodal forces.
quad_b(xy,xi,eta): B and Jacobian determinant; quad_stiffness(xy,D): stiffness,D.
solve_model(nodes,quads,constitutive,loads=None,bars=(),springs=(),prescribed=None).
constitutive: diagonal 3-vector or symmetric positive-definite 3x3 matrix, or
per-element 3x3 matrices. It maps [eps_x,eps_y,gamma_xy] to [Nx,Ny,Nxy].
loads: Nx2 applied nodal forces. bars: [{id,nodes:[i,j],EA}] with force-valued EA.
springs: [{id,node,direction:[dx,dy],k}], k in force/length; directions normalized.
prescribed: {interleaved_XY_DOF:displacement}. All indices are zero-based.
Returns displacements Nx2, element_resultants Mx3 at element CENTRES, signed
bar_forces [{id,force}], springs [{id,node,displacement,reaction:[Rx,Ry]}],
total_applied, equilibrium_force_residual, equilibrium_moment_residual,
free_residual_max, strain_energy. Spring reactions are external support forces.
Centre resultants are not edge/Gauss-point maxima. Validate source requirements,
mesh convergence, equilibrium and a supplied verification example independently.
The library contains no task geometry, material choices, load combinations or answers.
'''


def numerical_command(directory):
    if not isinstance(directory, str) or not directory or '\0' in directory:
        raise ValueError('A task-local directory is required')
    source = Path(__file__).with_name('numerics.py').read_bytes()
    payload = {'directory':directory,'source':base64.b64encode(source).decode(),
               'sha256':hashlib.sha256(source).hexdigest(),'api':API}
    program = '''import base64,hashlib,json,os,tempfile
from pathlib import Path
import numpy,scipy
data=json.loads(PAYLOAD)
root=Path(data['directory']);root.mkdir(parents=True,exist_ok=True)
path=root/'numerics.py';source=base64.b64decode(data['source'])
if path.exists() and path.read_bytes()!=source:
    raise ValueError('Refusing to overwrite a different numerics.py; choose another directory')
if not path.exists():
    fd,temporary=tempfile.mkstemp(prefix='.numerics-',dir=root)
    try:
        with os.fdopen(fd,'wb') as f:f.write(source)
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)
assert hashlib.sha256(path.read_bytes()).hexdigest()==data['sha256']
print(json.dumps({'ok':True,'path':str(path.resolve()),'sha256':data['sha256'],
    'numpy':numpy.__version__,'scipy':scipy.__version__,'api':data['api']}))
'''.replace('PAYLOAD',repr(json.dumps(payload)))
    return python_command(program)
