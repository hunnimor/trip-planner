"""Rebuild the small, explicitly illustrative offline catalogue."""
import json
from pathlib import Path

places = {
    "Shanghai": [
        ("The Bund", "Historic architecture, waterfront promenade, skyline and river walk", 0, "06:00", "22:00", "外滩"),
        ("Shanghai Museum", "History, Bronze Age collections, Chinese art and calligraphy museum", 0, "09:00", "17:00", "上海博物馆"),
        ("Yuyuan Garden", "Classical garden, architecture, pavilions and small ponds", 40, "09:00", "16:30", "豫园"),
        ("Shanghai Urban Planning Exhibition Center", "Architecture, urban history and city planning museum", 0, "09:00", "17:00", "上海城市规划展示馆"),
        ("Century Park", "Nature, gardens and a lakeside walk", 0, "08:00", "19:00", "世纪公园"),
        ("M50 Art District", "Contemporary art galleries and industrial architecture", 0, "10:00", "18:00", "莫干山路50号"),
    ],
    "Beijing": [
        ("Jingshan Park", "Historic garden, outdoor walk and city views", 10, "06:30", "20:00", "景山公园"),
        ("Capital Museum", "History, traditional architecture and Chinese art", 0, "09:00", "17:00", "首都博物馆"),
        ("Temple of Heaven", "Historic architecture, park and gardens", 30, "08:00", "17:00", "天坛"),
        ("798 Art Zone", "Contemporary art and galleries", 0, "10:00", "18:00", "798艺术区"),
        ("Olympic Forest Park", "Nature, gardens, lake and outdoor promenade", 0, "07:00", "20:00", "奥林匹克森林公园"),
    ],
    "Hangzhou": [
        ("West Lake", "Lake, gardens, waterfront walking and heritage", 0, "06:00", "21:00", "西湖"),
        ("China National Silk Museum", "History, textile museum and gardens", 0, "09:00", "17:00", "中国丝绸博物馆"),
        ("Lingyin Temple", "Temple architecture, forest and history", 45, "08:00", "17:00", "灵隐寺"),
        ("Hangzhou Botanical Garden", "Botanical garden and park", 15, "07:00", "17:00", "杭州植物园"),
        ("Hefang Street", "Architecture, history and local shops", 0, "09:00", "21:00", "河坊街"),
    ],
}
hotels = {
    "Shanghai": [("Riverside House", "waterfront, near metro", 420), ("Garden Courtyard", "quiet, garden, breakfast", 370), ("People’s Square Rooms", "central, near metro, family rooms", 530)],
    "Beijing": [("North Gate Inn", "neighborhood hotel near subway", 320), ("Courtyard Garden Hotel", "garden, historic architecture, breakfast", 480)],
    "Hangzhou": [("West Lake Rooms", "close to lake and park, quiet", 360), ("Metro House Hangzhou", "near metro and railway station", 280)],
}
connections = [
    ("Beijing", "Shanghai", "G101", "07:30", "12:00", 553),
    ("Beijing", "Shanghai", "G17", "13:15", "17:45", 553),
    ("Shanghai", "Beijing", "G28", "18:00", "22:35", 565),
    ("Shanghai", "Beijing", "G14", "11:55", "16:35", 553),
    ("Shanghai", "Hangzhou", "G7315", "08:00", "08:55", 83),
    ("Hangzhou", "Shanghai", "G7342", "18:30", "19:28", 83),
    ("Beijing", "Hangzhou", "G31", "08:00", "12:38", 632),
    ("Hangzhou", "Beijing", "G40", "17:45", "22:38", 632),
]
records = []
for city, entries in places.items():
    for index, (name, description, price, opens, closes, alias) in enumerate(entries):
        records.append(dict(id=f"{city}-attraction-{index}", kind="attraction", city=city, name=name, description=description, price=price, opens=opens, closes=closes, alias=alias))
for city, entries in hotels.items():
    for index, (name, description, price) in enumerate(entries):
        records.append(dict(id=f"{city}-hotel-{index}", kind="hotel", city=city, name=name, description=description, price=price, beds=2))
for origin, city, name, departure, arrival, price in connections:
    records.append(dict(id=f"demo-{name}", kind="train", city=city, origin=origin, name=name, departure=departure, arrival=arrival, price=price))
path = Path(__file__).resolve().parents[1] / "data/demo.json"
path.write_text(json.dumps({"source": "Китай · учебный каталог", "version": "demo-1", "illustrative": True, "records": records}, ensure_ascii=False, indent=2) + "\n")
