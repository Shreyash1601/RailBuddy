import requests

url = "https://api.irctc.dev/api/v1/trains/12182/chart-vacant?boardingStation=SGO&date=2026-12-22&class=ALL"
headers = {
    "x-api-key": "re_live_0ae43a97dcdc79996872464de93712af",
    "accept": "application/json"
}

response = requests.get(url, headers=headers)
print(response.json())