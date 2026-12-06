"""Point-in-polygon test (ray casting). Coordinates are [lat, lng]."""


def point_in_polygon(lat, lng, polygon):
    """Return True if (lat, lng) is inside polygon (list of [lat, lng] corners)."""
    if lat is None or lng is None or not polygon:
        return False
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        yi, xi = polygon[i][0], polygon[i][1]   # lat, lng
        yj, xj = polygon[j][0], polygon[j][1]
        intersects = ((xi > lng) != (xj > lng)) and (
            lat < (yj - yi) * (lng - xi) / (xj - xi) + yi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def bounding_box(polygon):
    """Return (min_lat, min_lng, max_lat, max_lng) for a polygon."""
    lats = [p[0] for p in polygon]
    lngs = [p[1] for p in polygon]
    return min(lats), min(lngs), max(lats), max(lngs)
