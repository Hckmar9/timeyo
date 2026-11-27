import datetime as dt
import html
import json
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

import folium
import pandas as pd
import streamlit as st
from geopy.exc import GeopyError
from geopy.geocoders import Nominatim
from streamlit_folium import st_folium
from timezonefinder import TimezoneFinder

LOCATIONS_FILE = Path(__file__).with_name("saved_locations.json")
USER_AGENT = "timeyo/1.0 (https://github.com/Hckmar9/timeyo)"
TIME_FORMAT = "%H:%M:%S"
DATE_FORMAT = "%Y-%m-%d"
CARDS_PER_ROW = 4
SETTLEMENT_KEYS = ("city", "town", "village", "municipality", "hamlet")

DEFAULT_LOCATIONS = {
    "Mexico City (Mexico)": {"country": "Mexico", "state": "Mexico City", "latitude": 19.4326, "longitude": -99.1332},
    "Cancun (Mexico)": {"country": "Mexico", "state": "Quintana Roo", "latitude": 21.1619, "longitude": -86.8515},
    "Hermosillo (Mexico)": {"country": "Mexico", "state": "Sonora", "latitude": 29.0729, "longitude": -110.9559},
    "Tijuana (Mexico)": {"country": "Mexico", "state": "Baja California", "latitude": 32.5149, "longitude": -117.0382},
    "New York (USA)": {"country": "United States", "state": "New York", "latitude": 40.7128, "longitude": -74.0060},
    "Los Angeles (USA)": {"country": "United States", "state": "California", "latitude": 34.0522, "longitude": -118.2437},
    "Tokyo (Japan)": {"country": "Japan", "state": "Tokyo", "latitude": 35.6762, "longitude": 139.6503},
    "London (UK)": {"country": "United Kingdom", "state": "England", "latitude": 51.5074, "longitude": -0.1278},
}
DEFAULT_SELECTION = ["Mexico City (Mexico)", "Tijuana (Mexico)"]


@dataclass(frozen=True)
class TimeInfo:
    timezone: str
    local_time: dt.datetime

    @property
    def dst_offset(self) -> dt.timedelta:
        return self.local_time.dst() or dt.timedelta(0)

    @property
    def is_dst(self) -> bool:
        return self.dst_offset != dt.timedelta(0)

    @property
    def utc_offset(self) -> dt.timedelta:
        return self.local_time.utcoffset() or dt.timedelta(0)

    @property
    def standard_time(self) -> dt.datetime:
        return self.local_time - self.dst_offset

    @property
    def is_daytime(self) -> bool:
        return 6 <= self.local_time.hour < 18


Row = tuple[str, dict, TimeInfo]


@st.cache_resource
def get_timezone_finder() -> TimezoneFinder:
    return TimezoneFinder()


@st.cache_resource
def get_geocoder() -> Nominatim:
    return Nominatim(user_agent=USER_AGENT, timeout=10)


@st.cache_data
def timezone_at(latitude: float, longitude: float) -> str | None:
    return get_timezone_finder().timezone_at(lat=latitude, lng=longitude)


def location_timezone(name: str) -> str | None:
    location = st.session_state.locations[name]
    return timezone_at(location["latitude"], location["longitude"])


def get_time_info(location: dict, now_utc: dt.datetime) -> TimeInfo | None:
    timezone = timezone_at(location["latitude"], location["longitude"])
    if not timezone:
        return None
    return TimeInfo(timezone=timezone, local_time=now_utc.astimezone(ZoneInfo(timezone)))


def format_offset(offset: dt.timedelta) -> str:
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    hours, minutes = divmod(abs(total_minutes), 60)
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def load_locations() -> dict[str, dict]:
    if LOCATIONS_FILE.exists():
        try:
            return json.loads(LOCATIONS_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            st.sidebar.error(f"Error loading saved locations: {e}")
    return dict(DEFAULT_LOCATIONS)


def save_locations(locations: dict[str, dict]) -> None:
    try:
        LOCATIONS_FILE.write_text(json.dumps(locations, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        st.sidebar.error(f"Error saving locations: {e}")


@st.cache_data(ttl=3600, show_spinner="Searching…")
def search_places(query: str) -> dict[str, dict]:
    results = get_geocoder().geocode(
        query, exactly_one=False, limit=5, addressdetails=True, language="en", featuretype="settlement"
    )
    places = {}
    for result in results or []:
        address = result.raw.get("address", {})
        city = next((address[key] for key in SETTLEMENT_KEYS if key in address), result.raw.get("name", query))
        place = {
            "city": city,
            "state": address.get("state", ""),
            "country": address.get("country", ""),
            "latitude": result.latitude,
            "longitude": result.longitude,
        }
        places.setdefault(place_label(place), place)
    return places


def place_label(place: dict) -> str:
    return ", ".join(filter(None, (place["city"], place["state"], place["country"])))


def init_state() -> None:
    if "locations" not in st.session_state:
        st.session_state.locations = load_locations()
    if "selected_locations" not in st.session_state:
        st.session_state.selected_locations = DEFAULT_SELECTION
    st.session_state.selected_locations = [
        name for name in st.session_state.selected_locations if name in st.session_state.locations
    ]


def add_place(place: dict) -> None:
    name = f"{place['city']} ({place['country']})"
    existing = st.session_state.locations.get(name)
    if existing and existing["state"] != place["state"]:
        name = f"{place['city']}, {place['state']} ({place['country']})"
    st.session_state.locations[name] = {key: place[key] for key in ("country", "state", "latitude", "longitude")}
    save_locations(st.session_state.locations)
    if name not in st.session_state.selected_locations:
        st.session_state.selected_locations = [*st.session_state.selected_locations, name]
    st.session_state.place_query = ""
    st.toast(f"Added {place['city']} to your dashboard.", icon="📍")


def render_add_location() -> None:
    with st.sidebar.expander("➕ Add location"):
        query = st.text_input("Search for a city", placeholder="e.g. Montreal", key="place_query").strip()
        if not query:
            return

        try:
            places = search_places(query)
        except GeopyError as e:
            st.error(f"Search service error: {e}")
            return

        if not places:
            st.warning(f"No places found for “{query}”.")
            return

        label = st.selectbox("Pick a match", list(places))
        st.button("Add to dashboard", on_click=add_place, args=(places[label],), type="primary", use_container_width=True)


def build_rows(selected: list[str], now_utc: dt.datetime) -> list[Row]:
    rows = []
    for name in selected:
        location = st.session_state.locations[name]
        if info := get_time_info(location, now_utc):
            rows.append((name, location, info))
    return rows


def short_name(name: str) -> str:
    return name.split(" (")[0]


def format_relative(offset: dt.timedelta) -> str:
    total_minutes = int(offset.total_seconds() // 60)
    if total_minutes == 0:
        return "Same time"
    sign = "+" if total_minutes > 0 else "-"
    hours, minutes = divmod(abs(total_minutes), 60)
    return f"{sign}{hours}h {minutes}m" if minutes else f"{sign}{hours}h"


def describe_period(local_time: dt.datetime) -> str:
    if 9 <= local_time.hour < 18:
        return "🟢 Business hours"
    if 6 <= local_time.hour < 22:
        return "🟡 Off hours"
    return "🌙 Night"


def render_planner(reference_timezone: str | None) -> dt.datetime | None:
    with st.expander("🗓️ Plan a time"):
        st.caption("Pick a date and time in the reference location to see it everywhere else.")
        enabled = st.toggle("Use a custom time", disabled=reference_timezone is None)
        planned_date = st.date_input("Date", disabled=not enabled)
        planned_time = st.time_input("Time", value=dt.time(9, 0), step=900, disabled=not enabled)

    if not (enabled and reference_timezone):
        return None
    return dt.datetime.combine(planned_date, planned_time, tzinfo=ZoneInfo(reference_timezone)).astimezone(dt.UTC)


def render_cards(rows: list[Row], reference: str | None, time_format: str) -> None:
    reference_info = next((info for name, _, info in rows if name == reference), None)

    for start in range(0, len(rows), CARDS_PER_ROW):
        columns = st.columns(CARDS_PER_ROW)
        for column, (name, location, info) in zip(columns, rows[start : start + CARDS_PER_ROW]):
            if name == reference or reference_info is None:
                delta = None
            else:
                delta = f"{format_relative(info.utc_offset - reference_info.utc_offset)} vs {short_name(reference)}"
            with column.container(border=True):
                st.metric(
                    label=f"{'☀️' if info.is_daytime else '🌙'} {short_name(name)}",
                    value=info.local_time.strftime(time_format),
                    delta=delta,
                    delta_color="off",
                    help=f"{location['state'] or location['country']} · {info.timezone}",
                )
                st.caption(
                    f"{info.local_time:%a, %b %d} · {info.local_time.tzname()} · {format_offset(info.utc_offset)}"
                )
                st.caption(f"{describe_period(info.local_time)}{' · ⭐ Reference' if name == reference else ''}")


def render_table(rows: list[Row]) -> None:
    df = pd.DataFrame(
        {
            "Location": short_name(name),
            "Country/Region": ", ".join(filter(None, (location["state"], location["country"]))),
            "Local Time": info.local_time.strftime(TIME_FORMAT),
            "TZ Type": info.local_time.tzname(),
            "Time Zone": info.timezone,
            "Date": info.local_time.strftime(DATE_FORMAT),
            "DST Active": info.is_dst,
            "UTC Offset": format_offset(info.utc_offset),
            "Standard Time": info.standard_time.strftime(TIME_FORMAT),
        }
        for name, location, info in rows
    )
    st.dataframe(df, hide_index=True, use_container_width=True)


def render_times(selected: list[str], reference: str | None, planned_utc: dt.datetime | None) -> None:
    rows = build_rows(selected, planned_utc or dt.datetime.now(dt.UTC))
    render_cards(rows, reference, "%H:%M" if planned_utc else TIME_FORMAT)
    with st.expander("📋 Full details"):
        render_table(rows)


def render_map(rows: list[Row]) -> None:
    world_map = folium.Map(location=[20, 0], zoom_start=2, tiles="OpenStreetMap")

    for name, location, info in rows:
        popup = (
            f"<b>{html.escape(name)}</b><br>"
            f"Local time: {info.local_time.strftime(TIME_FORMAT)}<br>"
            f"Date: {info.local_time.strftime(DATE_FORMAT)}<br>"
            f"Time Zone: {info.timezone}<br>"
            f"DST Active: {'Yes' if info.is_dst else 'No'}<br>"
            f"UTC Offset: {format_offset(info.utc_offset)}<br>"
            f"Standard Time: {info.standard_time.strftime(TIME_FORMAT)}"
        )
        folium.Marker(
            location=[location["latitude"], location["longitude"]],
            popup=folium.Popup(popup, max_width=300),
            tooltip=f"{name}: {info.local_time.strftime('%H:%M')}",
            icon=folium.Icon(color="blue" if info.is_daytime else "darkblue", icon="clock", prefix="fa"),
        ).add_to(world_map)

    st_folium(world_map, height=450, use_container_width=True, returned_objects=[])


def main() -> None:
    st.set_page_config(
        page_title="Global Time Zone Dashboard",
        page_icon="🌍",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.title("🌍 Global Time Zone Dashboard")
    st.caption("Compare local times around the world, with daylight saving time and regional policies built in.")

    init_state()

    st.sidebar.header("Settings")
    with st.sidebar:
        selected = st.multiselect("Locations", options=list(st.session_state.locations), key="selected_locations")
        if st.session_state.get("reference") not in selected:
            st.session_state.pop("reference", None)
        reference = st.selectbox(
            "Reference location",
            options=selected,
            format_func=short_name,
            key="reference",
            disabled=not selected,
        )
        reference_timezone = location_timezone(reference) if reference else None
        planned_utc = render_planner(reference_timezone)
    render_add_location()

    if not selected:
        st.info("Select one or more locations in the sidebar to get started.")
        return

    if planned_utc:
        planned_local = planned_utc.astimezone(ZoneInfo(reference_timezone))
        st.info(f"🗓️ Showing times for **{planned_local:%a, %b %d at %H:%M}** in **{short_name(reference)}**.")
        render_times(selected, reference, planned_utc)
    else:
        st.fragment(run_every=1)(render_times)(selected, reference, None)

    st.subheader("🗺️ Map")
    render_map(build_rows(selected, planned_utc or dt.datetime.now(dt.UTC)))

    st.caption(
        "Time information is based on the IANA Time Zone Database. "
        "Time policies may change, so use this tool as a reference only."
    )


if __name__ == "__main__":
    main()
