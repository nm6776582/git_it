"""Small linear membrane/bar/spring kernel using caller-supplied consistent units.

No task geometry, material constants, answer tables or benchmark identifiers.
Coordinates, constitutive matrices, axial rigidities, spring stiffnesses and
loads must be supplied in ONE consistent force/length system.
"""
import warnings


def quad_b(coordinates, xi, eta):
    import numpy as np
    xy = np.asarray(coordinates, dtype=float)
    if xy.shape != (4, 2) or not np.isfinite(xy).all():
        raise ValueError('A quadrilateral needs four finite XY coordinates')
    derivatives = .25 * np.array([
        [-(1-eta), -(1-xi)], [(1-eta), -(1+xi)],
        [(1+eta), (1+xi)], [-(1+eta), (1-xi)]])
    jacobian = xy.T @ derivatives
    determinant = float(np.linalg.det(jacobian))
    if determinant <= 0 or not np.isfinite(determinant):
        raise ValueError('Quadrilateral must have positive Jacobians and counterclockwise nodes')
    gradients = derivatives @ np.linalg.inv(jacobian)
    b = np.zeros((3, 8))
    b[0, 0::2] = gradients[:, 0]
    b[1, 1::2] = gradients[:, 1]
    b[2, 0::2] = gradients[:, 1]
    b[2, 1::2] = gradients[:, 0]
    return b, determinant


def quad_stiffness(coordinates, constitutive):
    import numpy as np
    d = np.asarray(constitutive, dtype=float)
    if d.shape == (3,):
        d = np.diag(d)
    if (d.shape != (3, 3) or not np.isfinite(d).all() or
            not np.allclose(d, d.T) or np.linalg.eigvalsh(d).min() <= 0):
        raise ValueError('Constitutive matrix must be finite, symmetric and positive definite')
    k = np.zeros((8, 8))
    g = 1 / np.sqrt(3)
    for xi in (-g, g):
        for eta in (-g, g):
            b, determinant = quad_b(coordinates, xi, eta)
            k += b.T @ d @ b * determinant
    return k, d


def consistent_edge_load(coordinates, density_start, density_end=None):
    """Exact two-node load vector for a linearly varying vector line load."""
    import numpy as np
    xy = np.asarray(coordinates, dtype=float)
    a = np.asarray(density_start, dtype=float)
    b = a if density_end is None else np.asarray(density_end, dtype=float)
    if xy.shape != (2, 2) or a.shape != (2,) or b.shape != (2,):
        raise ValueError('Edge needs two XY points and two-component load densities')
    length = float(np.linalg.norm(xy[1]-xy[0]))
    if length <= 0 or not np.isfinite([*xy.ravel(), *a, *b]).all():
        raise ValueError('Edge and load densities must be finite with positive length')
    return np.array([length*(2*a+b)/6, length*(a+2*b)/6])


def structured_rectangle(width, height, spacing):
    """Axis-aligned square mesh, nodes ordered by Y then X."""
    import numpy as np
    if not np.isfinite([width, height, spacing]).all() or min(width, height, spacing) <= 0:
        raise ValueError('Positive finite dimensions and spacing are required')
    nx, ny = round(width/spacing), round(height/spacing)
    if not (np.isclose(nx*spacing, width) and np.isclose(ny*spacing, height)):
        raise ValueError('Rectangle dimensions must be integer multiples of spacing')
    nodes = np.array([(i*spacing, j*spacing) for j in range(ny+1) for i in range(nx+1)],dtype=float)
    cells = []
    for j in range(ny):
        for i in range(nx):
            n = j*(nx+1)+i
            cells.append([n, n+1, n+nx+2, n+nx+1])
    return nodes, np.asarray(cells, dtype=int)


def nearest_node(nodes, point, grid_spacing=None, grid_origin=(0.,0.)):
    """Nearest Euclidean node; optional regular-grid ties use nearest-even bins.

    The grid rule only breaks equal-distance ties. It cannot select a node
    farther from the actual point. Without a grid, ties use the first index.
    """
    import numpy as np
    xy=np.asarray(nodes,dtype=float);point=np.asarray(point,dtype=float)
    if xy.ndim!=2 or xy.shape[1]!=2 or point.shape!=(2,) or not np.isfinite(xy).all() or not np.isfinite(point).all():
        raise ValueError('Finite XY nodes and point required')
    distance=((xy-point)**2).sum(axis=1)
    tied=np.flatnonzero(np.isclose(distance,distance.min(),rtol=1e-12,atol=1e-12))
    if grid_spacing is not None and len(tied)>1:
        if grid_spacing<=0 or not np.isfinite(grid_spacing):raise ValueError('Positive grid spacing required')
        origin=np.asarray(grid_origin,dtype=float)
        target=origin+np.rint((point-origin)/grid_spacing)*grid_spacing
        return int(tied[np.argmin(((xy[tied]-target)**2).sum(axis=1))])
    return int(tied[0])


def solve_model(nodes, quads, constitutive, loads=None, bars=(), springs=(), prescribed=None):
    """Solve with interleaved XY DOFs; return signed forces/displacements.

    bars: dictionaries with nodes=[i,j], EA and optional id.
    springs: dictionaries with node, direction=[dx,dy], k and optional id.
    prescribed: map of DOF index to prescribed displacement (default none).
    constitutive: one 3-vector/3x3 matrix or a per-element list of matrices.
    """
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import MatrixRankWarning, spsolve
    xy = np.asarray(nodes, dtype=float)
    raw_cells = np.asarray(quads)
    cells = raw_cells.astype(int)
    if xy.ndim != 2 or xy.shape[1] != 2 or not len(xy) or not np.isfinite(xy).all():
        raise ValueError('Finite XY nodes are required')
    if cells.size == 0:
        cells = np.empty((0, 4), dtype=int)
    if (cells.ndim != 2 or cells.shape[1] != 4 or
            (cells.size and (not np.array_equal(raw_cells, cells) or cells.min() < 0 or cells.max() >= len(xy)))):
        raise ValueError('Quadrilateral connectivity must contain valid integer node indices')
    ndof = 2*len(xy)
    f = np.zeros((len(xy), 2)) if loads is None else np.asarray(loads, dtype=float)
    if f.shape != xy.shape or not np.isfinite(f).all():
        raise ValueError('Loads must be one finite XY force vector per node')
    f = f.ravel()
    rows, columns, values = [], [], []

    def add(dofs, stiffness):
        rows.extend(np.repeat(dofs, len(dofs)).tolist())
        columns.extend(np.tile(dofs, len(dofs)).tolist())
        values.extend(stiffness.ravel().tolist())

    material = np.asarray(constitutive, dtype=float)
    element_data = []
    for index, cell in enumerate(cells):
        d = material[index] if material.ndim == 3 else material
        stiffness, d = quad_stiffness(xy[cell], d)
        dofs = np.array([[2*n, 2*n+1] for n in cell]).ravel()
        add(dofs, stiffness)
        element_data.append((dofs, d, stiffness, quad_b(xy[cell], 0, 0)[0]))
    bar_data = []
    for bar in bars:
        i, j = bar['nodes']
        if not (0 <= i < len(xy) and 0 <= j < len(xy)):
            raise ValueError('Bar has an invalid node index')
        delta = xy[j]-xy[i]
        length = float(np.linalg.norm(delta))
        ea = float(bar['EA'])
        if length <= 0 or ea <= 0 or not np.isfinite([length, ea]).all():
            raise ValueError('Bar length and axial rigidity must be positive and finite')
        direction = delta/length
        q = np.concatenate((-direction, direction))
        dofs = np.array([2*i, 2*i+1, 2*j, 2*j+1])
        add(dofs, ea/length*np.outer(q, q))
        bar_data.append((bar.get('id'), dofs, q, ea/length))
    spring_data = []
    for spring in springs:
        node, k = spring['node'], float(spring['k'])
        direction = np.asarray(spring['direction'], dtype=float)
        if not 0 <= node < len(xy) or direction.shape != (2,) or not np.isfinite(direction).all():
            raise ValueError('Spring node and two-component direction must be valid')
        norm = float(np.linalg.norm(direction))
        if norm <= 0 or k <= 0 or not np.isfinite(k):
            raise ValueError('Spring direction and stiffness must be nonzero/positive')
        direction = direction/norm
        dofs = np.array([2*node, 2*node+1])
        add(dofs, k*np.outer(direction, direction))
        spring_data.append((spring.get('id'), node, dofs, direction, k))
    stiffness = coo_matrix((values, (rows, columns)), shape=(ndof, ndof)).tocsr()
    prescribed = prescribed or {}
    fixed = np.array(sorted(prescribed), dtype=int)
    if len(fixed) and (fixed.min() < 0 or fixed.max() >= ndof):
        raise ValueError('Invalid prescribed DOF')
    u = np.zeros(ndof)
    if len(fixed):
        u[fixed] = [prescribed[int(n)] for n in fixed]
        if not np.isfinite(u).all(): raise ValueError('Prescribed displacements must be finite')
    free = np.setdiff1d(np.arange(ndof), fixed)
    if len(free):
        rhs = f[free] - stiffness[free][:, fixed] @ u[fixed]
        with warnings.catch_warnings():
            warnings.simplefilter('error', MatrixRankWarning)
            u[free] = spsolve(stiffness[free][:, free], rhs)
    if not np.isfinite(u).all(): raise ValueError('Nonfinite displacement solution')
    residual = stiffness @ u - f
    fixed_reactions = np.zeros(ndof); fixed_reactions[fixed] = residual[fixed]
    spring_reactions = np.zeros_like(xy)
    spring_rows = []
    for identity, node, dofs, direction, k in spring_data:
        extension = float(direction @ u[dofs])
        reaction = -k*extension*direction
        spring_reactions[node] += reaction
        spring_rows.append({'id':identity, 'node':int(node), 'displacement':extension, 'reaction':reaction.tolist()})
    total_reactions = spring_reactions + fixed_reactions.reshape((-1, 2))
    balance = f.reshape((-1, 2)) + total_reactions
    stress = [d @ b @ u[dofs] for dofs, d, k, b in element_data]
    return {'displacements':u.reshape((-1, 2)), 'element_resultants':np.asarray(stress),
            'bar_forces':[{'id':identity,'force':float(ea_over_l*(q @ u[dofs]))} for identity,dofs,q,ea_over_l in bar_data],
            'springs':spring_rows, 'total_applied':f.reshape((-1, 2)).sum(axis=0),
            'equilibrium_force_residual':balance.sum(axis=0),
            'equilibrium_moment_residual':float((xy[:,0]*balance[:,1]-xy[:,1]*balance[:,0]).sum()),
            'free_residual_max':float(np.max(np.abs(residual[free]))) if len(free) else 0.,
            'strain_energy':float(.5*u @ stiffness @ u)}
