import asyncio
import httpx

async def setup():
    async with httpx.AsyncClient() as client:
        r = await client.post("http://localhost:8000/auth/login", json={"email": "admin@booking.ru", "password": "admin123"})
        print("Login:", r.status_code)
        token = r.json().get("access_token")
        r = await client.post("http://localhost:8000/venues/", json={"name": "Шалфей и Полынь", "slug": "shalfey", "address": "ул. Примерная, 1"}, headers={"Authorization": f"Bearer {token}"})
        print("Venue:", r.status_code)
        venue_id = r.json().get("id")
        r = await client.post(f"http://localhost:8000/venues/{venue_id}/halls", json={"name": "Основной зал", "zone": "hall", "tables": [{"number": "1", "capacity": 2, "tags": ["тихо"], "pos_x": 100, "pos_y": 100}, {"number": "2", "capacity": 4, "tags": ["окно"], "pos_x": 200, "pos_y": 100}, {"number": "3", "capacity": 2, "tags": [], "pos_x": 300, "pos_y": 100}, {"number": "4", "capacity": 6, "tags": ["корпоратив"], "pos_x": 100, "pos_y": 200}]}, headers={"Authorization": f"Bearer {token}"})
        print("Hall:", r.status_code)
        r = await client.post(f"http://localhost:8000/venues/{venue_id}/halls", json={"name": "Веранда", "zone": "terrace", "tables": [{"number": "В1", "capacity": 2, "tags": ["веранда", "вид"], "pos_x": 100, "pos_y": 300}, {"number": "В2", "capacity": 4, "tags": ["веранда", "вид"], "pos_x": 200, "pos_y": 300}]}, headers={"Authorization": f"Bearer {token}"})
        print("Terrace:", r.status_code)
        print("Готово!")

asyncio.run(setup())
