"""Store searched offers under authenticated ownership for later supplier refresh."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import FlightOffer as StoredFlightOffer
from app.db.models import HotelOffer as StoredHotelOffer
from app.providers.schemas import FlightSearchResult, HotelSearchResult
from app.services.provider_search import FlightSearchInput, HotelSearchInput


async def store_flight_search(
    session: AsyncSession,
    user_id: UUID,
    request: FlightSearchInput,
    result: FlightSearchResult,
    *,
    trip_id: UUID | None = None,
) -> FlightSearchResult:
    """Persist flight source IDs/prices and annotate response with opaque owned IDs."""
    if not isinstance(result, FlightSearchResult) or result.provider != "duffel":
        return result
    for offer in result.offers:
        if not offer.segments:
            continue
        first, last = offer.segments[0], offer.segments[-1]
        if last.arrival_at <= first.departure_at:
            continue
        row = StoredFlightOffer(
            user_id=user_id,
            trip_id=trip_id,
            provider=offer.provider,
            provider_offer_id=offer.offer_id,
            origin=first.departure_airport_code or request.origin,
            destination=last.arrival_airport_code or request.destination,
            departure_datetime=first.departure_at,
            arrival_datetime=last.arrival_at,
            airline=offer.airline,
            price=offer.price,
            currency=offer.currency,
            expires_at=offer.expires_at,
            provider_metadata={
                "source_mode": offer.source_mode,
                "segments": [s.model_dump(mode="json") for s in offer.segments],
                "search": request.model_dump(mode="json"),
            },
        )
        session.add(row)
        await session.flush()
        offer.verification_offer_id = str(row.id)
    await session.commit()
    return result


async def store_hotel_search(
    session: AsyncSession,
    user_id: UUID,
    request: HotelSearchInput,
    result: HotelSearchResult,
    *,
    trip_id: UUID | None = None,
) -> HotelSearchResult:
    """Persist each individually selectable LiteAPI rate and its search context."""
    if not isinstance(result, HotelSearchResult) or result.provider != "liteapi":
        return result
    for hotel in result.hotels:
        for rate in hotel.rates:
            if not rate.offer_id or rate.total_price is None or not rate.currency:
                continue
            row = StoredHotelOffer(
                user_id=user_id,
                trip_id=trip_id,
                provider="liteapi",
                provider_offer_id=rate.offer_id,
                hotel_name=hotel.hotel_name or hotel.hotel_id,
                destination=hotel.city or request.city_name or request.iata_code or "unknown",
                check_in=request.checkin,
                check_out=request.checkout,
                room_count=len(request.occupancies),
                guest_count=sum(o.adults + len(o.children) for o in request.occupancies),
                price=rate.total_price,
                currency=rate.currency,
                expires_at=rate.expires_at,
                provider_metadata={
                    "hotel_id": hotel.hotel_id,
                    "room_id": rate.room_id,
                    "mapped_room_id": rate.mapped_room_id,
                    "room_name": rate.room_name,
                    "search": request.model_dump(mode="json"),
                    "source_mode": result.source_mode,
                    "original_rate": rate.model_dump(
                        mode="json", exclude={"verification_offer_id"}
                    ),
                    "verified_at_search": datetime.now(UTC).isoformat(),
                },
            )
            session.add(row)
            await session.flush()
            rate.verification_offer_id = str(row.id)
    await session.commit()
    return result
