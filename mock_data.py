"""Twenty mocked comparable listings for local development and tests."""

from .models import Listing


MOCK_LISTINGS = [
    Listing("1001", "Vintage leather weekender bag - brown", 149.99, 0, "Used - Excellent", "Minor surface wear; all zippers work."),
    Listing("1002", "Leather travel duffel bag, brown, large", 169.00, 12.50, "Used - Good", "Light scratches on the base. Shoulder strap included."),
    Listing("1003", "Full grain leather weekend bag", 189.99, 0, "New", "New old stock with tags attached."),
    Listing("1004", "Brown leather overnight bag", 129.99, 9.99, "Used - Good", "Shows normal patina. Interior is clean."),
    Listing("1005", "Leather carry-on duffle, vintage", 115.00, 15.00, "Used - Fair", "One small stain near the inside pocket; otherwise functional."),
    Listing("1006", "Handmade leather weekender", 205.00, 0, "New", "Handmade full-grain leather. Includes dust bag."),
    Listing("1007", "Leather duffle travel bag", 139.50, 8.75, "Used - Excellent", "Very clean with light edge wear."),
    Listing("1008", "Brown leather gym and travel bag", 99.95, 14.95, "Used - Good", "Small scuff on front panel; no odor."),
    Listing("1009", "Classic leather weekender bag", 159.00, 0, "Used - Excellent", "Barely used. Hardware and lining are intact."),
    Listing("1010", "Leather overnight holdall", 124.99, 7.99, "Used - Good", "Minor scratches and normal wear shown in photos."),
    Listing("1011", "Premium leather travel duffel", 229.00, 0, "New", "New with tags; genuine full-grain leather."),
    Listing("1012", "Leather weekender carry-on", 145.00, 10.00, "Used - Good", "One missing zipper pull on interior pocket; main zipper works."),
    Listing("1013", "Vintage brown leather duffle", 134.95, 0, "Used - Good", "Vintage wear and patina. No structural damage."),
    Listing("1014", "Leather travel bag, large", 179.99, 11.25, "New", "New without tags. Includes detachable strap."),
    Listing("1015", "Leather weekend bag", 109.99, 6.99, "Used - Fair", "Untested zipper and sold as-is; lining has a tear."),
    Listing("1016", "Minimalist leather duffel", 155.00, 0, "Used - Excellent", "Excellent condition; no notable flaws."),
    Listing("1017", "Brown leather travel holdall", 124.00, 13.50, "Used - Good", "Some discoloration from storage; fully functional."),
    Listing("1018", "Full grain overnight leather bag", 199.50, 0, "New", "New handmade item; small natural marks in leather."),
    Listing("1019", "Leather weekender bag, dark brown", 139.99, 5.99, "Used - Excellent", "Lightly used, clean interior, strap included."),
    Listing("1020", "Leather duffel bag clearance", 89.99, 12.99, "Used - Fair", "For parts or repair; handle stitching is loose."),
]


def get_mock_listings() -> list[Listing]:
    """Return a fresh list so callers cannot mutate the fixture."""

    return list(MOCK_LISTINGS)
