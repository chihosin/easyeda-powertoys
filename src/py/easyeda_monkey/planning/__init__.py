"""Local design synthesis in board mm. Requires the design extra.

All editing operations return a new Design in result.design. None invokes an
external router or creates physical evidence. Refill and inspect separately.
"""

from ._space import ViaSpec
from .paths import PairRoute, Route, differential_route, route
from .placement import Placement, optimize_placement, pose_grid
from .planes import PowerZone, Stitch, power_pour, return_corridors, stitch_return

__all__ = [
    "PairRoute",
    "Placement",
    "PowerZone",
    "Route",
    "Stitch",
    "ViaSpec",
    "differential_route",
    "optimize_placement",
    "pose_grid",
    "power_pour",
    "return_corridors",
    "route",
    "stitch_return",
]
