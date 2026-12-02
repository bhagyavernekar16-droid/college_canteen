import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

# --- 1. CANTEEN STATE (In-Memory Prototype Data) ---
state = {
    "session": "Lunch (12:30 PM - 2:00 PM)",
    "total_plates": 250,
    "safety_buffer": 10,
    "current_minute": 0,          # Simulated minutes elapsed in session
    "expiry_minutes": 40,         # Tokens not marked "Arrived" after 40 mins expire
    "next_token_num": 1,
    "tables": [
        {"id": f"T{i}", "capacity": 4, "used": 0, "tokens": []}
        for i in range(1, 11)       # 10 tables x 4 seats = 40 seats
    ],
    "menu": [
        {"name": "Masala Dosa", "price": 50, "rating": 4.8, "ratings_count": 42},
        {"name": "Veg Thali", "price": 90, "rating": 4.6, "ratings_count": 31},
        {"name": "Paneer Roll", "price": 70, "rating": 4.4, "ratings_count": 19},
        {"name": "Cold Coffee", "price": 40, "rating": 4.9, "ratings_count": 55},
    ],
    "tokens": [],
}


def safe_limit():
    return max(0, state["total_plates"] - state["safety_buffer"])


def active_booked_count():
    return sum(
        t["group_size"]
        for t in state["tokens"]
        if t["status"] in ("BOOKED", "ARRIVED")
    )


def remaining_safe_slots():
    return max(0, safe_limit() - active_booked_count())

def kitchen_prep_wave():
    # Counts exact plates needed for active BOOKED orders (fresh wave, zero guesswork)
    wave = {}
    for tok in state["tokens"]:
        if tok["status"] == "BOOKED":
            dish = tok["dish"]
            wave[dish] = wave.get(dish, 0) + tok["group_size"]
    return wave

def mark_dish_sold_out(dish_name, sold_out=True):
    for m in state["menu"]:
        if m["name"] == dish_name:
            m["available"] = not sold_out


def add_or_update_dish(name, price):
    name = name.strip()
    if not name:
        return
    for m in state["menu"]:
        if m["name"].lower() == name.lower():
            m["price"] = price
            m["available"] = True
            return
    state["menu"].append({
        "name": name,
        "price": price,
        "rating": 4.5,
        "ratings_count": 1,
        "available": True,
    })



def assign_table(token_id, group_size):
    # Prefer a table with exact remaining fit first, then any table with enough space
    candidates = [tbl for tbl in state["tables"] if (tbl["capacity"] - tbl["used"]) >= group_size]
    if not candidates:
        return None
    candidates.sort(key=lambda tbl: (tbl["capacity"] - tbl["used"]) - group_size)
    chosen = candidates[0]
    chosen["used"] += group_size
    chosen["tokens"].append(token_id)
    return chosen["id"]


def release_table(token_id):
    for tbl in state["tables"]:
        if token_id in tbl["tokens"]:
            for tok in state["tokens"]:
                if tok["id"] == token_id:
                    tbl["used"] = max(0, tbl["used"] - tok["group_size"])
            tbl["tokens"].remove(token_id)


def expire_old_tokens():
    expired_now = []
    for tok in state["tokens"]:
        if tok["status"] == "BOOKED":
            if (state["current_minute"] - tok["booked_at_min"]) >= state["expiry_minutes"]:
                tok["status"] = "EXPIRED"
                release_table(tok["id"])
                expired_now.append(tok["id"])
    return expired_now


def ordered_call_queue():
    # Priority tokens come first, then FIFO by token number
    active = [t for t in state["tokens"] if t["status"] in ("BOOKED", "ARRIVED")]
    return sorted(active, key=lambda t: (0 if t["priority"] != "NORMAL" else 1, t["num"]))


# --- 2. HTML INTERFACE ---
def render_html(message="",role="student"):
    queue_rows = ""
    for tok in ordered_call_queue():
        badge = "PRIORITY" if tok["priority"] != "NORMAL" else "REGULAR"
        if role=="worker":
            arrived_btn = (
                f'<form method="POST" action="/arrive" style="display:inline;">'
                f'<input type="hidden" name="token_id" value="{tok["id"]}">'
                f'<button type="submit">Mark Arrived</button></form>'
                if tok["status"] == "BOOKED"
                else "Seated / seated"
        )
        else:
            arrived_btn = "Ready/In progress" if tok["status"] == "BOOKED" else "Seated / seated" 


        queue_rows += (
            f"<tr>"
            f"<td><b>{tok['id']}</b></td>"
            f"<td>{tok['name']}</td>"
            f"<td>{badge} ({tok['priority']})</td>"
            f"<td>{tok['group_size']}</td>"
            f"<td>{tok['dish']}</td>"
            f"<td>{tok['payment']}</td>"
            f"<td>{tok['table_id'] or 'Waitlist'}</td>"
            f"<td>{tok['status']}</td>"
            f"<td>{arrived_btn}</td>"
            f"</tr>"
        )

    wave = kitchen_prep_wave()
    wave_cards = "".join(
        f"<div class='card small' style='border-left: 4px solid #f59e0b;'>"
        f"<b>{dish}</b><br><span style='font-size:20px'>{qty}</span> fresh plate(s) to cook</div>"
        for dish, qty in wave.items()
    ) or "<div class='card small'>No pending wave — kitchen has zero idle prep!</div>"    

    expired_list = [t["id"] for t in state["tokens"] if t["status"] == "EXPIRED"]
    expired_text = ", ".join(expired_list) if expired_list else "None"

    menu_options = "".join(
        f'<option value="{m["name"]}">{m["name"]} — ₹{m["price"]} ({m["rating"]}★)</option>'
        for m in state["menu"]
        if m.get("available", True)
    )

    menu_rows = "".join(
        f"<tr><td>{m['name']}{' (SOLD OUT)' if not m.get('available', True) else ''}</td>"
        f"<tr><td>{m['name']}</td><td>₹{m['price']}</td><td>{m['rating']}★ ({m['ratings_count']})</td></tr>"
        for m in sorted(state["menu"], key=lambda x: x["rating"], reverse=True)
    )

    table_cards = "".join(
        f"<div class='card small'><b>{tbl['id']}</b>: {tbl['used']}/{tbl['capacity']} seats "
        f"({', '.join(tbl['tokens']) if tbl['tokens'] else 'Empty'})</div>"
        for tbl in state["tables"]
    )

    banner = f"<div class='banner'>{message}</div>" if message else ""
    
    # Role switcher links for student vs worker interface
    role_switcher = f"""
      <div style="margin: 10px 0 14px;">
        <a href="/?role=student" style="padding:7px 14px; border-radius:5px; text-decoration:none; font-weight:bold; background:{'#2563eb' if role == 'student' else '#e5e7eb'}; color:{'#fff' if role == 'student' else '#1f2937'};">Student Interface</a>
        <a href="/?role=worker" style="padding:7px 14px; border-radius:5px; text-decoration:none; font-weight:bold; background:{'#2563eb' if role == 'worker' else '#e5e7eb'}; color:{'#fff' if role == 'worker' else '#1f2937'};">Canteen Worker Interface</a>
      </div>
    """

    student_section = f"""
      <div class="grid">
        <div class="card">
          <h2>1. Book Token & Pre-Order</h2>
          <form method="POST" action="/book?role=student">
            <input name="name" placeholder="Student / Guest Name" required><br>
            <select name="dish">{menu_options}</select><br>
            <label>Group Size: <input type="number" name="group_size" value="1" min="1" max="4" style="width:60px"></label>
            <label>Priority:
              <select name="priority">
                <option value="NORMAL">Normal</option>
                <option value="SENIOR_50+">Senior (50+)</option>
                <option value="MEDICAL">Medical / Unwell</option>
              </select>
            </label><br>
            <label>Payment:
              <select name="payment">
                <option value="PREPAID">Pre-Paid (Fast Lane)</option>
                <option value="COUNTER">Pay at Counter</option>
              </select>
            </label><br>
            <button type="submit">Generate Token</button>
          </form>
        </div>

        <div class="card">
          <h2>2. Rate a Dish</h2>
          <form method="POST" action="/rate?role=student">
            <select name="dish">{menu_options}</select>
            <select name="stars">
              <option value="5">5★</option>
              <option value="4">4★</option>
              <option value="3">3★</option>
              <option value="2">2★</option>
              <option value="1">1★</option>
            </select>
            <button type="submit" class="secondary">Submit Rating</button>
          </form>
        </div>
      </div>
    """

    worker_section = f"""
      <h2>Live Kitchen Prep Wave (Cook Exact Fresh Demand)</h2>
      <div class="grid">{wave_cards}</div>

      <div class="grid">
        <div class="card">
          <h2>1. Time & Expiry Controls</h2>
          <form method="POST" action="/advance?role=worker" style="display:inline;">
            <input type="hidden" name="minutes" value="10">
            <button type="submit" class="secondary">+10 Min</button>
          </form>
          <form method="POST" action="/advance?role=worker" style="display:inline;">
            <input type="hidden" name="minutes" value="40">
            <button type="submit" class="secondary">+40 Min (Test Expiry)</button>
          </form>
          <p style="margin-top:10px;"><b>Expired / Reclaimed Tokens:</b> {expired_text}</p>
        </div>

        <div class="card">
          <h2>2. Menu & Capacity Controls</h2>
          <form method="POST" action="/worker/toggle_dish?role=worker">
            <select name="dish">
              {"".join(f'<option value="{m["name"]}">{m["name"]} ({"Available" if m.get("available", True) else "SOLD OUT"})</option>' for m in state["menu"])}
            </select>
            <select name="status">
              <option value="sold_out">Mark Sold Out</option>
              <option value="available">Mark Available</option>
            </select>
            <button type="submit" class="secondary">Update Dish</button>
          </form>
          <hr>
          <form method="POST" action="/worker/dish_price?role=worker">
            <input name="dish_name" placeholder="Dish name (e.g. Idli Vada)" required>
            <input type="number" name="price" placeholder="Price ₹" min="1" value="40" style="width:85px" required>
            <button type="submit" class="secondary">Save Dish & Price</button>
          </form>
          <hr>
          <form method="POST" action="/worker/capacity?role=worker">
            <label>Total Plates: <input type="number" name="total_plates" value="{state['total_plates']}" min="10" style="width:80px"></label>
            <button type="submit" class="secondary">Update Cap</button>
          </form>
        </div>
      </div>
    """

    active_role_block = student_section if role == "student" else worker_section

    return f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <title>HackSprint Canteen Prototype</title>
  <style>
    body {{ font-family: Arial, sans-serif; max-width: 1050px; margin: 24px auto; padding: 0 16px; background: #f7f8fa; color: #1f2937; }}
    h1, h2 {{ margin-bottom: 8px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin: 16px 0; }}
    .card {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 8px; padding: 14px; }}
    .small {{ padding: 10px; font-size: 13px; }}
    .banner {{ background: #ecfdf5; border: 1px solid #10b981; color: #065f46; padding: 10px 14px; border-radius: 6px; margin-bottom: 14px; }}
    table {{ width: 100%; border-collapse: collapse; background: #fff; margin-top: 8px; }}
    th, td {{ border: 1px solid #e5e7eb; padding: 8px; text-align: left; font-size: 14px; }}
    th {{ background: #f3f4f6; }}
    input, select, button {{ padding: 7px 10px; margin: 4px 2px; }}
    button {{ cursor: pointer; background: #2563eb; color: #fff; border: none; border-radius: 5px; }}
    button.secondary {{ background: #4b5563; }}
  </style>
</head>
<body>
  <h1>Smart Campus Canteen — Hackathon Prototype</h1>
  <p><b>Session:</b> {state["session"]} | <b>Elapsed Time:</b> {state["current_minute"]} min (Expiry at {state["expiry_minutes"]} min)</p>
  {banner}
  {role_switcher}
  <div class="grid">
    <div class="card"><b>Total Plates</b><br><span style="font-size:22px">{state["total_plates"]}</span></div>
    <div class="card"><b>Safe Bookable Cap</b><br><span style="font-size:22px">{safe_limit()}</span> <small>(Buffer: {state["safety_buffer"]})</small></div>
    <div class="card"><b>Active Seats Booked</b><br><span style="font-size:22px">{active_booked_count()}</span></div>
    <div class="card"><b>Remaining Safe Slots</b><br><span style="font-size:22px">{remaining_safe_slots()}</span></div>
  </div>

  <h2>Live Kitchen Prep Wave (Cook Exact Fresh Demand)</h2>
  <div class="grid">{wave_cards}</div>

  <div class="grid">
    <div class="card">
      <h2>1. Book Token & Pre-Order</h2>
      <form method="POST" action="/book">
        <input name="name" placeholder="Student / Guest Name" required><br>
        <select name="dish">{menu_options}</select><br>
        <label>Group Size: <input type="number" name="group_size" value="1" min="1" max="4" style="width:60px"></label>
        <label>Priority:
          <select name="priority">
            <option value="NORMAL">Normal</option>
            <option value="SENIOR_50+">Senior (50+)</option>
            <option value="MEDICAL">Medical / Unwell</option>
          </select>
        </label><br>
        <label>Payment:
          <select name="payment">
            <option value="PREPAID">Pre-Paid (Fast Lane)</option>
            <option value="COUNTER">Pay at Counter</option>
          </select>
        </label><br>
        <button type="submit">Generate Token</button>
      </form>
    </div>

    <div class="card">
      <h2>2. Staff & Time Controls</h2>
      <form method="POST" action="/advance" style="display:inline;">
        <input type="hidden" name="minutes" value="10">
        <button type="submit" class="secondary">+10 Min</button>
      </form>
      <form method="POST" action="/advance" style="display:inline;">
        <input type="hidden" name="minutes" value="40">
        <button type="submit" class="secondary">+40 Min (Test Expiry)</button>
      </form>
      <p style="margin-top:10px;"><b>Expired / Reclaimed Tokens:</b> {expired_text}</p>
      <hr>
      <h3>Rate a Dish</h3>
      <form method="POST" action="/rate">
        <select name="dish">{menu_options}</select>
        <select name="stars">
          <option value="5">5★</option>
          <option value="4">4★</option>
          <option value="3">3★</option>
          <option value="2">2★</option>
          <option value="1">1★</option>
        </select>
        <button type="submit" class="secondary">Submit Rating</button>
      </form>
    </div>
  </div>

  <div class="card">
      <h2>3. Canteen Worker Controls</h2>
      <form method="POST" action="/worker/toggle_dish">
        <select name="dish">
          {"".join(f'<option value="{m["name"]}">{m["name"]} ({"Available" if m.get("available", True) else "SOLD OUT"})</option>' for m in state["menu"])}
        </select>
        <select name="status">
          <option value="sold_out">Mark Sold Out</option>
          <option value="available">Mark Available</option>
        </select>
        <button type="submit" class="secondary">Update Dish</button>
      </form>
      <hr>
      <form method="POST" action="/worker/dish_price">
        <input name="dish_name" placeholder="Dish name (e.g. Idli Vada)" required>
        <input type="number" name="price" placeholder="Price ₹" min="1" value="40" style="width:85px" required>
        <button type="submit" class="secondary">Save Dish & Price</button>
      </form>
      <hr>
      <form method="POST" action="/worker/capacity">
        <label>Total Plates: <input type="number" name="total_plates" value="{state['total_plates']}" min="10" style="width:80px"></label>
        <button type="submit" class="secondary">Update Cap</button>
      </form>
    </div>

  <h2>3. Live Token Queue (Priority First)</h2>
  <table>
    <tr>
      <th>Token</th><th>Name</th><th>Queue Type</th><th>Group</th>
      <th>Dish</th><th>Payment</th><th>Table</th><th>Status</th><th>Action</th>
    </tr>
    {queue_rows or "<tr><td colspan='9'>No active tokens yet.</td></tr>"}
  </table>

  <h2>4. Table Packing Status (4-Seater Tables)</h2>
  <div class="grid">{table_cards}</div>

  <h2>5. Top-Rated Dishes Today</h2>
  <table>
    <tr><th>Dish</th><th>Price</th><th>Rating</th></tr>
    {menu_rows}
  </table>
</body>
</html>"""


# --- 3. HTTP REQUEST HANDLER ---
class CanteenHandler(BaseHTTPRequestHandler):
    def _send_html(self, html, status=200):
        data = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_form(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8")
        return {k: v[0] for k, v in parse_qs(body).items()}

    def do_GET(self):
        parsed = urlparse(self.path)  # >>> ADD THIS <<<
        role = parse_qs(parsed.query).get("role", ["student"])[0]  # >>> ADD THIS <<<
        if role not in ("student", "worker"):  # >>> ADD THIS <<<
            role = "student"

            
        if parsed.path == "/api/state":
            payload = json.dumps(state, indent=2).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self._send_html(render_html(role=role))

    def do_POST(self):
        parsed = urlparse(self.path)  
        default_role = "worker" if parsed.path.startswith("/worker") or parsed.path in ("/arrive", "/advance") else "student"  
        role = parse_qs(parsed.query).get("role", [default_role])[0]  
        if role not in ("student", "worker"):  
            role = default_role

        form = self._read_form()
        msg = ""

        if parsed.path == "/book":
            name = form.get("name", "Student").strip() or "Student"
            group_size = max(1, min(4, int(form.get("group_size", 1))))
            priority = form.get("priority", "NORMAL")
            dish = form.get("dish", state["menu"][0]["name"])
            payment = form.get("payment", "PREPAID")

            if group_size > remaining_safe_slots():
                msg = f"Cannot book {group_size} slot(s): only {remaining_safe_slots()} safe slot(s) remaining (safety buffer active)."
            else:
                tok_id = f"TKN-{state['next_token_num']:03d}"
                table_id = assign_table(tok_id, group_size)
                state["tokens"].append({
                    "id": tok_id,
                    "num": state["next_token_num"],
                    "name": name,
                    "group_size": group_size,
                    "priority": priority,
                    "dish": dish,
                    "payment": payment,
                    "table_id": table_id,
                    "booked_at_min": state["current_minute"],
                    "status": "BOOKED",
                })
                state["next_token_num"] += 1
                msg = f"Issued {tok_id} for {name} (Group: {group_size}, Table: {table_id or 'Waitlist'})."

        elif parsed.path == "/arrive":
            tok_id = form.get("token_id")
            for tok in state["tokens"]:
                if tok["id"] == tok_id and tok["status"] == "BOOKED":
                    tok["status"] = "ARRIVED"
                    msg = f"{tok_id} marked as ARRIVED in canteen."

        elif parsed.path == "/advance":
            mins = int(form.get("minutes", 10))
            state["current_minute"] += mins
            expired = expire_old_tokens()
            msg = f"Advanced time by +{mins} min (Now: {state['current_minute']} min)."
            if expired:
                msg += f" Expired & freed slots for: {', '.join(expired)}."

        elif parsed.path == "/rate":
            dish = form.get("dish")
            stars = int(form.get("stars", 5))
            for m in state["menu"]:
                if m["name"] == dish:
                    total_score = m["rating"] * m["ratings_count"] + stars
                    m["ratings_count"] += 1
                    m["rating"] = round(total_score / m["ratings_count"], 1)
                    msg = f"Updated {dish} rating to {m['rating']}★."

        elif parsed.path == "/worker/toggle_dish":
            dish = form.get("dish")
            sold_out = form.get("status") == "sold_out"
            mark_dish_sold_out(dish, sold_out)
            msg = f"{dish} marked as {'SOLD OUT' if sold_out else 'AVAILABLE'}."

        elif parsed.path == "/worker/dish_price":
            dish_name = form.get("dish_name", "")
            price = max(1, int(form.get("price", 40)))
            add_or_update_dish(dish_name, price)
            msg = f"Saved '{dish_name.strip()}' at ₹{price}."

        elif parsed.path == "/worker/capacity":
            new_cap = max(state["safety_buffer"], int(form.get("total_plates", state["total_plates"])))
            state["total_plates"] = new_cap
            msg = f"Updated session total plates to {new_cap} (Safe cap: {safe_limit()})."            

        self._send_html(render_html(msg, role=role))

    def log_message(self, format, *args):
        return  # Keep terminal clean during live demos


if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", 8000), CanteenHandler)
    print("Running at http://127.0.0.1:8000 — Press Ctrl+C to stop.")
    server.serve_forever()