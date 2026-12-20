from typing import Literal

OFFICIAL_SERVICES = {
    "booking": ("IRCTC train search", "https://www.irctc.co.in/nget/train-search"),
    "schedule": (
        "National Train Enquiry System",
        "https://enquiry.indianrail.gov.in/ntes/",
    ),
    "pnr": (
        "Indian Railways Passenger Reservation Enquiry",
        "https://indianrail.gov.in/enquiry/PNR/PnrEnquiry.jsp",
    ),
}


def get_official_railway_link(
    service: Literal["booking", "schedule", "pnr"],
) -> dict[str, str]:
    """Get an official webpage where the traveller can check details or book directly.

    Args:
        service: Use booking for booking, fares, or seats. Use schedule for
            timetables or running status, and pnr to check an existing ticket.
    """
    name, url = OFFICIAL_SERVICES[service]
    return {"name": name, "url": url}
