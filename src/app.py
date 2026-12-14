import json
import os
import requests
import subprocess
import xmltodict
from datetime import datetime
from fastapi import FastAPI, Header, HTTPException
from ncclient import manager
from netmiko import ConnectHandler
from pathlib import Path
from pydantic import BaseModel

class DeviceConfig(BaseModel):
    device_type: str
    host: str
    username: str
    password: str
    port: int = 22
    timeout: int = 10

class BackupRequest(BaseModel):
    targets: list[str] = ["cat8k", "cat9k"]

def set_env():
    script_dir = Path(__file__).resolve().parent.parent
    os.chdir(script_dir)
    os.makedirs("logs", exist_ok=True)
    os.makedirs("data", exist_ok=True)

def log(marker, **fields):
    data = " ".join(f"{key}={value}" for key, value in fields.items())
    with open("logs/lab6.log", "a") as f:
        f.write(f"{datetime.now().isoformat()} {marker} {data}\n")

def save_json(filename, payload) -> None:
    with open(Path("data") / filename, "w", encoding="utf-8") as f:
        f.write(json.dumps(payload, indent=2, ensure_ascii=False))

app = FastAPI()
set_env()
token = os.getenv("WEBHOOK_TOKEN", "changeme")
device = DeviceConfig(
    device_type="cisco_ios",
    host=os.getenv("DEVICE_HOST"),
    username=os.getenv("DEVICE_USER"),
    password=os.getenv("DEVICE_PASS"),
    port=22,
    timeout=10
)

@app.on_event("startup")
def startup():
    log("[SERVER_STARTED]")

def validate_token(x_webhook_token: str | None):
    if token == "changeme":
        log("[SECURITY_VALIDATION=FAIL]", reason="WEBHOOK_TOKEN_NOT_CONFIGURED")
        raise HTTPException(status_code=500, detail="Webhook token not configured on server")
    elif x_webhook_token != token:
        log("[SECURITY_VALIDATION=FAIL]", reason="WEBHOOK_TOKEN_MISMATCH")
        raise HTTPException(status_code=401, detail="Unauthorized")
    else:
        log("[SECURITY_VALIDATION=PASS]")

@app.post("/joke")
def joke(x_webhook_token: str | None = Header(default=None)):
    validate_token(x_webhook_token)
    log("[WEBHOOK_RECEIVED=/joke]")
    try:
        r = requests.get("https://icanhazdadjoke.com/", headers={"Accept": "application/json"}, timeout=10)
        log("[JOKE_API_CALLED]")
        data = r.json()
        save_json("joke.json", data)
        with open("data/joke.txt", "w") as f:
            f.write(data["joke"])
        log("[RAW_SAVED=joke.json]")
        return data
    except requests.RequestException as e:
        log("[JOKE_API_ERROR]", error=str(e))
        raise HTTPException(status_code=502, detail="Error fetching joke")

@app.post("/card/draw")
def card(x_webhook_token: str | None = Header(default=None)):
    validate_token(x_webhook_token)
    log("[WEBHOOK_RECEIVED=/card/draw]")
    try:
        deck = requests.get(f"https://deckofcardsapi.com/api/deck/new/shuffle/?deck_count=1", timeout=10).json()
        draw = requests.get(f"https://deckofcardsapi.com/api/deck/{deck['deck_id']}/draw/?count=1", timeout=10).json()
        log("[CARD_API_CALLED]")
        save_json("card.json", draw)
        card = draw["cards"][0]
        with open("data/card.txt", "w") as f:
            f.write(f"{card['value']} of {card['suit']}")
        log("[RAW_SAVED=card.json]")
        return {"Value": card["value"], "Suit": card["suit"], "Code": card["code"]}
    except requests.RequestException as e:
        log("[CARD_API_ERROR]", error=str(e))
        raise HTTPException(status_code=502, detail="Error drawing card")

@app.post("/device/command")
def device_command(x_webhook_token: str | None = Header(default=None)):
    validate_token(x_webhook_token)
    log("[WEBHOOK_RECEIVED=/device/command]")
    try:
        if not all([device.host, device.username, device.password]):
            raise EnvironmentError("Missing required credentials for Netmiko connection")
        with ConnectHandler(**device.model_dump()) as conn:
            log("[CONNECT_OK: NETMIKO]")
            versiondata = conn.send_command("show version")
        log("[NETWORK_DEVICE_CALLED]")
        with open("data/device_cmd.txt", "w") as f:
            f.write(versiondata)
        return {"status": "ok", "lines": len(versiondata.splitlines())}
    except EnvironmentError as e:
        log("[DEVICE_COMMAND_ENV_ERROR]", error=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        log("[DEVICE_COMMAND_ERROR]", error=str(e))
        raise HTTPException(status_code=502, detail="Error executing device command")

@app.post("/restconf/system")
def restconf(x_webhook_token: str | None = Header(default=None)):
    validate_token(x_webhook_token)
    log("[WEBHOOK_RECEIVED=/restconf/system]")
    try:
        if not all([device.host, device.username, device.password]):
            raise EnvironmentError("Missing required credentials for RESTCONF connection")
        req = requests.get(
            f"https://{device.host}/restconf/data/Cisco-IOS-XE-native:native/hostname",
            auth=(device.username, device.password),
            headers={"Accept": "application/yang-data+json"},
            verify=False,
            timeout=20
            )
        log("[RESTCONF_CALLED]")
        data = req.json()
        save_json("restconf_system.json", data)
        log("[RAW_SAVED=restconf_system.json]")
        return {"status": req.status_code, "data": data}
    except EnvironmentError as e:
        log("[RESTCONF_ENV_ERROR]", error=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except requests.RequestException as e:
        log("[RESTCONF_API_ERROR]", error=str(e))
        raise HTTPException(status_code=502, detail="Error fetching RESTCONF data")

@app.post("/netconf/system")
def netconf(x_webhook_token: str | None = Header(default=None)):
    validate_token(x_webhook_token)
    log("[WEBHOOK_RECEIVED=/netconf/system]") 
    try:
        if not all([device.host, device.username, device.password]):
            raise EnvironmentError("Missing required credentials for NETCONF connection")
        with manager.connect(
            host=device.host,
            port=830,
            username=device.username,
            password=device.password,
            hostkey_verify=False,
            timeout=device.timeout
        ) as d:
            log("[NETCONF_CALLED]")
            xml_data = d.get_config(source="running", filter=(
                "subtree",
                '<filter><native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native"><hostname/></native></filter>')
            ).xml
        with open("data/netconf_system.xml", "w") as f:
            f.write(xml_data)
        log("[RAW_SAVED=netconf_system.xml]")
        return xmltodict.parse(xml_data)
    except EnvironmentError as e:
        log("[NETCONF_ENV_ERROR]", error=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        log("[NETCONF_API_ERROR]", error=str(e))
        raise HTTPException(status_code=502, detail="Error fetching NETCONF data")

@app.post("/backup/ansible")
def backup_ansible(x_webhook_token: str | None = Header(default=None)):
    validate_token(x_webhook_token)
    log("[BACKUP_CALLED] targets=%s", ",".join(targets))
    request = BackupRequest()
    targets = list(dict.fromkeys(request.targets))
    command = ["ansible-playbook", "playbooks/backup.yml", "--limit", ",".join(targets)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=180, check=False)
        if result.returncode != 0:
            raise Exception(f"Ansible playbook failed with return code {result.returncode}: {result.stderr.strip()}")
    except FileNotFoundError as e:
        log("[ANSIBLE_EXEC_NOT_FOUND]", error=str(e))
        raise HTTPException(status_code=503, detail="Ansible is not available")
    except subprocess.TimeoutExpired as e:
        log("[ANSIBLE_BACKUP_TIMEOUT]", error=str(e))
        raise HTTPException(status_code=504, detail="Ansible backup timed out")
    except Exception as e:
        log("[ANSIBLE_BACKUP_ERROR]", error=str(e))
        raise HTTPException(status_code=500, detail="Ansible backup failed")

    backups = []
    for hostname in targets:
        backup_file = f"data/backups/{hostname}_running_config.txt"
        if not os.path.isfile(backup_file) or os.path.getsize(backup_file) == 0:
            log("[BACKUP_FILE_MISSING]", hostname=hostname)
            raise HTTPException(status_code=500, detail=f"Backup file not created for: {hostname}")
        backups.append({"hostname": hostname, "file": f"/app/data/backups/{hostname}_running_config.txt"})

    log("[BACKUP_FILES_SAVED]")
    log("[BACKUP_OK]")
    return {"status": "success" , "message": "Device Backups Completed" , "backups": backups}
            
@app.get("/health")
def health():
    return {"status": "healthy"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)