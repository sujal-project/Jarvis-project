"""
Weather lookup — Section 13's "Web Communicator (requests)... checking
public weather data". Uses Open-Meteo, which needs no API key and no
account signup, so there's nothing for you to configure to make this work.
"""
import os
import requests

# Set these to your home coordinates so "what's the weather" needs no
# location in the sentence. The default below is Tokyo - set WEATHER_LAT / WEATHER_LON in .env to your own place.
DEFAULT_LAT = float(os.getenv("WEATHER_LAT", "35.68"))
DEFAULT_LON = float(os.getenv("WEATHER_LON", "139.69"))

WEATHER_CODES = {
    0: "clear skies", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
    45: "foggy", 48: "foggy with frost", 51: "light drizzle", 61: "light rain",
    63: "moderate rain", 65: "heavy rain", 71: "light snow", 80: "rain showers",
    95: "thunderstorms",
}


def get_weather_summary(lat: float = DEFAULT_LAT, lon: float = DEFAULT_LON) -> str:
    try:
        resp = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,weather_code,relative_humidity_2m",
                "temperature_unit": "celsius",
            },
            timeout=8,
        )
        resp.raise_for_status()
        current = resp.json()["current"]
        condition = WEATHER_CODES.get(current["weather_code"], "unusual conditions")
        return (
            f"{current['temperature_2m']}°C and {condition}, sir, "
            f"with {current['relative_humidity_2m']}% humidity."
        )
    except Exception:
        return "Couldn't reach the weather service, sir."
