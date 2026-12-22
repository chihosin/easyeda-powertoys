"""ISO 10303-21 faceted solids. Points are shared within a closed shell."""

import itertools
from io import StringIO
from math import hypot


def _text(name):
    return "".join(
        chr(c)
        if 32 <= c <= 126 and c not in (39, 92)
        else f"\\X2\\{c:04X}\\X0\\"
        if c <= 65535
        else f"\\X4\\{c:08X}\\X0\\"
        for c in map(ord, name)
    )


def write_step(groups, schema="ap214"):
    """Write (name, color, opacity, shells) groups with assembly product names."""
    if schema not in {"ap214", "ap242"}:
        raise ValueError("Unknown STEP schema")
    ap = (
        "AUTOMOTIVE_DESIGN"
        if schema == "ap214"
        else "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF"
    )
    out = StringIO()
    out.write(
        "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('PCB assembly'),'2;1');\n"
        "FILE_NAME('board.step','2000-01-01T00:00:00',(''),(''),'EasyEDA PowerToys','EasyEDA PowerToys','');\n"
        f"FILE_SCHEMA(('{ap}'));\nENDSEC;\nDATA;\n"
    )
    n = 0

    def add(data):
        nonlocal n
        n += 1
        out.write(f"#{n}={data};\n")
        return f"#{n}"

    app = add("APPLICATION_CONTEXT('mechanical design')")
    pctx = add(f"PRODUCT_CONTEXT('',{app},'mechanical')")
    dctx = add(f"PRODUCT_DEFINITION_CONTEXT('part definition',{app},'design')")
    mm = add("(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.))")
    rad = add("(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.))")
    sr = add("(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT())")
    tol = add(
        f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-7),{mm},'accuracy','')"
    )
    ctx = add(
        f"(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT(({tol})) GLOBAL_UNIT_ASSIGNED_CONTEXT(({mm},{rad},{sr})) REPRESENTATION_CONTEXT('','3D'))"
    )
    zero = add("CARTESIAN_POINT('',(0.,0.,0.))")
    z = add("DIRECTION('',(0.,0.,1.))")
    x = add("DIRECTION('',(1.,0.,0.))")

    def axis():
        return add(f"AXIS2_PLACEMENT_3D('',{zero},{z},{x})")

    def part(name, rep):
        p = add(f"PRODUCT('{name}','{name}','',({pctx}))")
        f = add(f"PRODUCT_DEFINITION_FORMATION('','',{p})")
        d = add(f"PRODUCT_DEFINITION('design','',{f},{dctx})")
        shape = add(f"PRODUCT_DEFINITION_SHAPE('','',{d})")
        add(f"SHAPE_DEFINITION_REPRESENTATION({shape},{rep})")
        add(f"PRODUCT_RELATED_PRODUCT_CATEGORY('part',$,({p}))")
        return d

    def style(rgb, alpha):
        color = add(
            f"COLOUR_RGB('',{','.join(f'{v / 255:.7f}' for v in bytes.fromhex(rgb[1:]))})"
        )
        fill = add(f"FILL_AREA_STYLE_COLOUR('',{color})")
        pattern = add(f"FILL_AREA_STYLE('',({fill}))")
        surface = add(f"SURFACE_STYLE_FILL_AREA({pattern})")
        if alpha < 1:
            tr = add(f"SURFACE_STYLE_TRANSPARENT({1 - alpha:.7f})")
            render = add(
                f"SURFACE_STYLE_RENDERING_WITH_PROPERTIES(.NORMAL_SHADING.,{color},({tr}))"
            )
            surface += "," + render
        side = add(f"SURFACE_SIDE_STYLE('',({surface}))")
        use = add(f"SURFACE_STYLE_USAGE(.BOTH.,{side})")
        return add(f"PRESENTATION_STYLE_ASSIGNMENT(({use}))")

    def solid(faces):
        points = {}

        def vertex(xyz):
            if xyz not in points:
                points[xyz] = add(
                    f"CARTESIAN_POINT('',({','.join(f'{v:.9f}' for v in xyz)}))"
                )
            return points[xyz]

        ids = []
        for rings in faces:
            bounds = []
            for i, ring in enumerate(rings):
                loop = add(f"POLY_LOOP('',({','.join(map(vertex, ring))}))")
                kind = "FACE_BOUND" if i else "FACE_OUTER_BOUND"
                bounds.append(add(f"{kind}('',{loop},.T.)"))
            pts = rings[0]

            def direction(d):
                length = hypot(*d)
                if not length:
                    raise ValueError("Collapsed STEP face")
                return add(
                    f"DIRECTION('',({','.join(f'{v / length:.12f}' for v in d)}))"
                )

            def normal(i, j, pts=pts):
                x, y = pts[0][i], pts[0][j]
                return sum(
                    (a[i] - x) * (b[j] - y) - (b[i] - x) * (a[j] - y)
                    for a, b in itertools.pairwise(pts)
                )

            normal_id = direction([normal(1, 2), normal(2, 0), normal(0, 1)])
            parallel = direction([b - a for a, b in zip(*pts[:2])])
            frame = add(
                f"AXIS2_PLACEMENT_3D('',{vertex(pts[0])},{normal_id},{parallel})"
            )
            plane = add(f"PLANE('',{frame})")
            ids.append(add(f"FACE_SURFACE('',({','.join(bounds)}),{plane},.T.)"))
        shell = add(f"CLOSED_SHELL('',({','.join(ids)}))")
        return add(f"FACETED_BREP('',{shell})")

    origin = axis()
    destinations = [axis() for _ in groups]
    rep = add(f"SHAPE_REPRESENTATION('',({origin},{','.join(destinations)}),{ctx})")
    root = part("PCB Assembly", rep)
    styles = []
    for dest, (name, rgb, opacity, shells) in zip(destinations, groups, strict=True):
        name = _text(name)
        local = axis()
        bodies = [solid(faces) for faces in shells]
        child = add(
            f"FACETED_BREP_SHAPE_REPRESENTATION('',({local},{','.join(bodies)}),{ctx})"
        )
        product = part(name, child)
        link = add(
            f"NEXT_ASSEMBLY_USAGE_OCCURRENCE('{name}','{name}','',{root},{product},$)"
        )
        shape = add(f"PRODUCT_DEFINITION_SHAPE('','',{link})")
        tx = add(f"ITEM_DEFINED_TRANSFORMATION('','',{local},{dest})")
        rel = add(
            f"(REPRESENTATION_RELATIONSHIP('','',{child},{rep}) REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION({tx}) SHAPE_REPRESENTATION_RELATIONSHIP())"
        )
        add(f"CONTEXT_DEPENDENT_SHAPE_REPRESENTATION({rel},{shape})")
        color = style(rgb, opacity)
        for body in bodies:
            styles.append(add(f"STYLED_ITEM('',({color}),{body})"))
    add(
        f"MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',({','.join(styles)}),{ctx})"
    )
    out.write("ENDSEC;\nEND-ISO-10303-21;\n")
    return out.getvalue().encode("ascii")
