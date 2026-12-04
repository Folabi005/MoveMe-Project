const account = document.querySelector("#account");
const welcome = document.querySelector("#welcome");
const dashboard = document.querySelector("#dashboard");
const notice = document.querySelector("#notice");
const tokenKey = "moveme.accessToken";
const userKey = "moveme.user";
let user = readUser();
let routeCache = [];

function readUser() {
  try { return JSON.parse(sessionStorage.getItem(userKey) || "null"); }
  catch { return null; }
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);
}

function money(cents) {
  return new Intl.NumberFormat("en-NG", {
    style: "currency", currency: "NGN", maximumFractionDigits: 2
  }).format(cents / 100);
}

function dateTime(value) {
  return new Date(value).toLocaleString(undefined, {
    weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit"
  });
}

function showNotice(message, isError = false) {
  notice.innerHTML = message ? `<div class="notice ${isError ? "error" : "success"}">${escapeHtml(message)}</div>` : "";
  notice.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

async function api(path, options = {}) {
  const headers = { ...(options.body ? { "Content-Type": "application/json" } : {}), ...options.headers };
  const token = sessionStorage.getItem(tokenKey);
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(path, { ...options, headers });
  const data = response.status === 204 ? {} : await response.json();
  if (!response.ok) {
    if (response.status === 401 && token) {
      sessionStorage.removeItem(tokenKey);
      sessionStorage.removeItem(userKey);
      user = null;
      render();
    }
    const error = data.error || {};
    const message = error.fields?.map((field) => `${field.field}: ${field.message}`).join("; ")
      || error.message || "The request could not be completed.";
    throw new Error(message);
  }
  return data;
}

function formData(form) {
  return Object.fromEntries(new FormData(form).entries());
}

function field(name, label, type = "text", attributes = "") {
  return `<label>${label}<input name="${name}" type="${type}" ${attributes}></label>`;
}

function routeOptions() {
  if (!routeCache.length) {
    return `<option value="">No routes configured — ask an administrator</option>`;
  }
  return `<option value="">Choose a configured route</option>${routeCache.map((route) =>
    `<option value="${route.id}">${escapeHtml(route.origin)} → ${escapeHtml(route.destination)}</option>`
  ).join("")}`;
}

function locationsFor(field) {
  const locations = new Set(routeCache.map((route) => route[field]));
  return [...locations].sort((a, b) => a.localeCompare(b))
    .map((location) => `<option value="${escapeHtml(location)}"></option>`)
    .join("");
}

function signOut() {
  sessionStorage.removeItem(tokenKey);
  sessionStorage.removeItem(userKey);
  user = null;
  render();
}

async function loadRoutes() {
  routeCache = (await api("/routes")).routes;
}

function render() {
  const signedIn = Boolean(user && sessionStorage.getItem(tokenKey));
  welcome.classList.toggle("hidden", signedIn);
  dashboard.classList.toggle("hidden", !signedIn);
  account.innerHTML = signedIn
    ? `${escapeHtml(user.full_name)} <button class="text-button" id="logout">Sign out</button>`
    : "Solo or shared. Always your call.";
  document.querySelector("#logout")?.addEventListener("click", signOut);
  for (const role of ["passenger", "driver", "admin"]) {
    document.querySelector(`#${role}-view`).classList.toggle("hidden", !signedIn || user.role !== role);
  }
  if (!signedIn) return;
  document.querySelector("#role-label").textContent = user.role.toUpperCase();
  document.querySelector("#greeting").textContent = `Hello, ${user.full_name.split(" ")[0]}.`;
  if (user.role === "passenger") renderPassenger();
  if (user.role === "driver") renderDriver();
  if (user.role === "admin") renderAdmin();
  document.querySelector("#issue-form").onsubmit = submitIssue;
}

function bookingCard(booking, showCancel = false) {
  return `<article class="ride">
    <div class="ride-top"><div><h3>${escapeHtml(booking.origin)} → ${escapeHtml(booking.destination)}</h3>
      <p>${dateTime(booking.departure_time)} · ${escapeHtml(booking.mode)}</p></div>
      <p class="fare">${money(booking.fare_cents)}</p></div>
    <p><span class="badge ${booking.status !== "confirmed" ? "alert" : ""}">${escapeHtml(booking.status.replaceAll("_", " "))}</span>
      &nbsp; Trip: ${escapeHtml(booking.departure_status.replaceAll("_", " "))}</p>
    ${booking.status === "pending_payment" ? `<button class="pay-now" data-id="${booking.id}">Complete payment</button>` : ""}
    ${showCancel && booking.status === "confirmed" ? `<button class="secondary cancel-booking" data-id="${booking.id}">Cancel booking</button>` : ""}
  </article>`;
}

async function renderPassenger() {
  const target = document.querySelector("#passenger-view");
  target.innerHTML = `<section class="card">
    <h2>Find your ride</h2><p class="card-subtitle">Search intercity routes across Nigeria. Type any city pair; bookable departures require a configured route and an available driver. Sample route fares and travel times are illustrative.</p>
    <form id="search-form" class="form-grid">
      <label>From<input name="origin" list="route-origins" placeholder="e.g. Lagos" minlength="2" maxlength="120" required autocomplete="off"></label>
      <datalist id="route-origins">${locationsFor("origin")}</datalist>
      <label>To<input name="destination" list="route-destinations" placeholder="e.g. Abuja" minlength="2" maxlength="120" required autocomplete="off"></label>
      <datalist id="route-destinations">${locationsFor("destination")}</datalist>
      <label>Travel style<select name="mode"><option value="solo">Solo</option><option value="pooled">Pooled</option></select></label>
      <label>When<select name="timing"><option value="immediate">Right now (next 15 min)</option><option value="scheduled">Schedule ahead</option></select></label>
      <label id="after-field" class="hidden">Depart after<input name="after" type="datetime-local"></label>
      <button type="submit" class="wide">Search available rides</button>
    </form>
    <div id="search-results" class="result-list"></div>
  </section>
  <div class="dashboard-grid">
    <section class="card"><div class="card-heading"><h2>Upcoming trips</h2></div><div id="upcoming-list" class="result-list"></div></section>
    <section class="card"><h2>Trip history</h2><div id="history-list" class="result-list"></div></section>
  </div>
  <section class="card"><h2>Notifications</h2><div id="notification-list" class="result-list"></div></section>`;
  const searchForm = target.querySelector("#search-form");
  searchForm.elements.timing.onchange = () => {
    target.querySelector("#after-field").classList.toggle("hidden", searchForm.elements.timing.value !== "scheduled");
  };
  searchForm.onsubmit = searchRides;
  target.querySelector("#search-results").innerHTML = `<div class="empty">Choose your route and search to see available departures.</div>`;
  try { await Promise.all([loadBookings(), loadNotifications()]); }
  catch (error) { showNotice(error.message, true); }
}

async function searchRides(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const values = formData(form);
  const results = document.querySelector("#search-results");
  results.innerHTML = `<div class="empty">Looking for available rides…</div>`;
  try {
    await loadRoutes();
    form.querySelector("#route-origins").innerHTML = locationsFor("origin");
    form.querySelector("#route-destinations").innerHTML = locationsFor("destination");
    const normalizeLocation = (value) => value.trim().normalize("NFKC").toLocaleLowerCase();
    const origin = normalizeLocation(values.origin);
    const destination = normalizeLocation(values.destination);
    const matchingRoutes = routeCache.filter((route) =>
      route.enabled
      && normalizeLocation(route.origin) === origin
      && normalizeLocation(route.destination) === destination
    );
    if (!matchingRoutes.length) {
      results.innerHTML = `<div class="empty">We couldn't find this city pair in MoveMe's current route catalog. Check the city names or ask an administrator to configure the route, duration and fares.</div>`;
      return;
    }
    const after = values.after ? new Date(values.after).toISOString() : "";
    const searches = await Promise.all(matchingRoutes.map((route) => {
      const query = new URLSearchParams({
        route_id: route.id, mode: values.mode, timing: values.timing
      });
      if (after) query.set("after", after);
      return api(`/departures/search?${query}`);
    }));
    const departures = searches.flatMap((data) => data.departures)
      .sort((left, right) => left.starts_at.localeCompare(right.starts_at));
    results.innerHTML = departures.length
      ? departures.map(departureCard).join("")
      : `<div class="empty">No availability for this route and travel style. Try another time or mode.</div>`;
    results.querySelectorAll(".book-ride").forEach((button) => {
      button.onclick = () => reserveRide(Number(button.dataset.id));
    });
  } catch (error) { showNotice(error.message, true); }
}

function departureCard(departure) {
  return `<article class="ride">
    <div class="ride-top"><div><h3>${escapeHtml(departure.origin)} → ${escapeHtml(departure.destination)}</h3>
      <p>${dateTime(departure.starts_at)} · ${escapeHtml(departure.driver)}</p>
      <p>${departure.available_capacity} ${departure.mode === "solo" ? "exclusive ride available" : `seat${departure.available_capacity === 1 ? "" : "s"} available`}</p>
    </div><p class="fare">${money(departure.fare_cents)}</p></div>
    <p><span class="badge">${escapeHtml(departure.mode)}</span> &nbsp; ${departure.duration_minutes} min</p>
    <button class="book-ride" data-id="${departure.id}">Choose this ride</button>
  </article>`;
}

async function reserveRide(departureId) {
  try {
    const response = await api(`/bookings?departure_id=${departureId}`, {
      method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() }
    });
    const booking = response.booking;
    if (booking.status === "pending_payment") await payFor(booking);
    await loadBookings();
    showNotice("Your booking has been updated.");
  } catch (error) { showNotice(error.message, true); }
}

async function payFor(booking) {
  const success = window.confirm(
    `Simulate a successful payment of ${money(booking.fare_cents)}?\nChoose Cancel to simulate a failed payment.`
  );
  const result = await api(`/bookings/${booking.id}/payment`, {
    method: "POST",
    headers: { "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify({ outcome: success ? "success" : "failure" })
  });
  showNotice(success ? "Payment simulated successfully; your seat is confirmed." : "Payment failed; the seat has been released.");
  return result;
}

async function loadBookings() {
  const [upcoming, history] = await Promise.all([
    api("/trips/upcoming"), api("/trips/history")
  ]);
  const upcomingList = document.querySelector("#upcoming-list");
  const historyList = document.querySelector("#history-list");
  if (upcomingList) upcomingList.innerHTML = upcoming.trips.length
    ? upcoming.trips.map((booking) => bookingCard(booking, true)).join("")
    : `<div class="empty">No upcoming trips yet.</div>`;
  if (historyList) historyList.innerHTML = history.trips.length
    ? history.trips.map((booking) => bookingCard(booking)).join("")
    : `<div class="empty">Your completed trips will appear here.</div>`;
  document.querySelectorAll(".cancel-booking").forEach((button) => {
    button.onclick = async () => {
      if (!window.confirm("Cancel this booking? A simulated refund will be recorded.")) return;
      try {
        await api(`/bookings/${button.dataset.id}/cancel`, { method: "POST" });
        await loadBookings();
        showNotice("Booking cancelled. Simulated refund recorded.");
      } catch (error) { showNotice(error.message, true); }
    };
  });
  document.querySelectorAll(".pay-now").forEach((button) => {
    button.onclick = async () => {
      try {
        const bookings = (await api("/bookings")).bookings;
        const booking = bookings.find((item) => item.id === Number(button.dataset.id));
        if (booking) await payFor(booking);
        await loadBookings();
      } catch (error) { showNotice(error.message, true); }
    };
  });
}

async function loadNotifications() {
  const element = document.querySelector("#notification-list");
  if (!element) return;
  const data = await api("/notifications");
  element.innerHTML = data.notifications.length
    ? data.notifications.map((item) => `<article class="ride"><p>${escapeHtml(item.message)}</p><p>${dateTime(item.created_at)}</p></article>`).join("")
    : `<div class="empty">No notifications yet.</div>`;
}

async function renderDriver() {
  const target = document.querySelector("#driver-view");
  target.innerHTML = `<div class="dashboard-grid">
    <div class="stack">
      <section class="card"><h2>Your vehicle</h2><p class="card-subtitle">Only an enabled driver with a vehicle can publish trips.</p>
        <form id="vehicle-form" class="form-grid">
          <label class="wide">Vehicle description<input name="description" required maxlength="160" placeholder="e.g. Blue Toyota Corolla"></label>
          <label>Registration<input name="registration_identifier" required maxlength="32"></label>
          <label>Passenger seats<input name="capacity" type="number" min="1" max="100" required></label>
          <button type="submit" class="wide">Save vehicle details</button>
        </form>
      </section>
      <section class="card"><h2>Publish a departure</h2>
        <form id="departure-form" class="form-grid">
          <label class="wide">Configured route<select name="route_id" required>${routeOptions()}</select></label>
          <label>Departure time<input name="starts_at" type="datetime-local" required></label>
          <label>Travel style<select name="mode"><option value="pooled">Pooled</option><option value="solo">Solo</option></select></label>
          <button class="wide" type="submit">Publish departure</button>
        </form>
      </section>
    </div>
    <section class="card"><div class="card-heading"><h2>Your departures</h2><button class="secondary" id="refresh-driver">Refresh</button></div>
      <div id="driver-departures" class="result-list"></div></section>
  </div>`;
  target.querySelector("#vehicle-form").onsubmit = saveVehicle;
  target.querySelector("#departure-form").onsubmit = publishDeparture;
  target.querySelector("#refresh-driver").onclick = loadDriverDepartures;
  try {
    const vehicle = (await api("/vehicles/me")).vehicle;
    if (vehicle) {
      const form = target.querySelector("#vehicle-form");
      form.elements.description.value = vehicle.description;
      form.elements.registration_identifier.value = vehicle.registration_identifier;
      form.elements.capacity.value = vehicle.capacity;
    }
    await loadDriverDepartures();
  } catch (error) { showNotice(error.message, true); }
}

async function saveVehicle(event) {
  event.preventDefault();
  const values = formData(event.currentTarget);
  values.capacity = Number(values.capacity);
  try {
    await api("/vehicles/me", { method: "PUT", body: JSON.stringify(values) });
    showNotice("Vehicle details saved.");
  } catch (error) { showNotice(error.message, true); }
}

async function publishDeparture(event) {
  event.preventDefault();
  const values = formData(event.currentTarget);
  values.route_id = Number(values.route_id);
  values.starts_at = new Date(values.starts_at).toISOString();
  try {
    await api("/departures", { method: "POST", body: JSON.stringify(values) });
    event.currentTarget.reset();
    await loadDriverDepartures();
    showNotice("Departure published.");
  } catch (error) { showNotice(error.message, true); }
}

async function loadDriverDepartures() {
  const element = document.querySelector("#driver-departures");
  if (!element) return;
  const data = await api("/departures/mine");
  element.innerHTML = data.departures.length
    ? data.departures.map(driverDepartureCard).join("")
    : `<div class="empty">No departures published yet.</div>`;
  element.querySelectorAll("[data-action]").forEach((button) => {
    button.onclick = () => driverAction(button.dataset.action, Number(button.dataset.id));
  });
}

function driverDepartureCard(item) {
  const nextStatus = { scheduled: "arrived", arrived: "in_progress", in_progress: "completed" }[item.status];
  const label = { arrived: "Mark arrived", in_progress: "Start trip", completed: "Complete trip" }[nextStatus];
  return `<article class="ride"><div class="ride-top"><div><h3>${escapeHtml(item.origin)} → ${escapeHtml(item.destination)}</h3>
    <p>${dateTime(item.starts_at)} · ${escapeHtml(item.mode)} · ${money(item.fare_cents)}</p>
    <p><span class="badge">${escapeHtml(item.status.replaceAll("_", " "))}</span> ${item.available_capacity} available</p></div></div>
    <div class="ride-actions">
      ${nextStatus ? `<button data-action="${nextStatus}" data-id="${item.id}">${label}</button>` : ""}
      ${["scheduled", "arrived"].includes(item.status) ? `<button class="danger" data-action="cancel" data-id="${item.id}">Cancel departure</button>` : ""}
      <button class="secondary" data-action="passengers" data-id="${item.id}">Passengers</button>
    </div><div id="passengers-${item.id}"></div></article>`;
}

async function driverAction(action, id) {
  try {
    if (action === "passengers") {
      const { passengers } = await api(`/departures/${id}/passengers`);
      const output = document.querySelector(`#passengers-${id}`);
      output.innerHTML = passengers.length
        ? `<div class="result-list">${passengers.map((p) => `<p>${escapeHtml(p.full_name)} · ${escapeHtml(p.phone)}</p>`).join("")}</div>`
        : `<p class="muted">No confirmed passengers yet.</p>`;
    } else if (action === "cancel") {
      if (!window.confirm("Cancel this departure and notify affected passengers?")) return;
      await api(`/departures/${id}/cancel`, { method: "POST" });
      showNotice("Departure cancelled. Affected passengers have been notified.");
      await loadDriverDepartures();
    } else {
      await api(`/departures/${id}/status`, { method: "POST", body: JSON.stringify({ status: action }) });
      await loadDriverDepartures();
      showNotice(`Trip status updated: ${action.replaceAll("_", " ")}.`);
    }
  } catch (error) { showNotice(error.message, true); }
}

async function renderAdmin() {
  const target = document.querySelector("#admin-view");
  target.innerHTML = `<div class="dashboard-grid">
    <div class="stack">
      <section class="card"><h2>Configure a route</h2><p class="card-subtitle">Add any city pair; fares are entered in NGN and published as fixed route prices.</p>
        <form id="route-form" class="form-grid">
          <label>Pickup point<input name="origin" required maxlength="120"></label>
          <label>Drop-off point<input name="destination" required maxlength="120"></label>
          <label>Duration (minutes)<input name="duration_minutes" type="number" min="1" max="1440" required></label>
          <label>Solo fare (NGN)<input name="solo_fare" type="number" min="1" required></label>
          <label>Pooled fare per seat (NGN)<input name="pooled_fare" type="number" min="1" required></label>
          <button class="wide" type="submit">Add route</button>
        </form>
      </section>
      <section class="card"><h2>Configured routes</h2><div id="admin-routes" class="result-list"></div></section>
    </div>
    <div class="stack">
      <section class="card"><h2>Driver access</h2><div id="driver-list" class="result-list"></div></section>
      <section class="card"><h2>Operational issues</h2><div id="issue-list" class="result-list"></div></section>
    </div>
  </div>`;
  target.querySelector("#route-form").onsubmit = createRoute;
  try { await loadAdminData(); }
  catch (error) { showNotice(error.message, true); }
}

async function createRoute(event) {
  event.preventDefault();
  const values = formData(event.currentTarget);
  const body = {
    origin: values.origin,
    destination: values.destination,
    duration_minutes: Number(values.duration_minutes),
    solo_fare_cents: Math.round(Number(values.solo_fare) * 100),
    pooled_fare_cents: Math.round(Number(values.pooled_fare) * 100)
  };
  try {
    await api("/admin/routes", { method: "POST", body: JSON.stringify(body) });
    event.currentTarget.reset();
    await loadAdminData();
    showNotice("Route created.");
  } catch (error) { showNotice(error.message, true); }
}

async function loadAdminData() {
  const [routes, drivers, issues] = await Promise.all([
    api("/admin/routes?include_disabled=true").catch(async () => ({ routes: await api("/routes").then((data) => data.routes) })),
    api("/admin/drivers"), api("/admin/issues")
  ]);
  routeCache = routes.routes;
  const routeList = document.querySelector("#admin-routes");
  routeList.innerHTML = routeCache.length ? routeCache.map((route) => `<article class="ride">
    <h3>${escapeHtml(route.origin)} → ${escapeHtml(route.destination)}</h3>
    <p>${route.duration_minutes} min · Solo ${money(route.solo_fare_cents)} · Pooled ${money(route.pooled_fare_cents)}
      · <span class="badge ${route.enabled ? "" : "alert"}">${route.enabled ? "enabled" : "disabled"}</span></p>
    <div class="ride-actions">
      <button class="secondary edit-route" data-id="${route.id}">Edit route / fares</button>
      <button class="secondary route-toggle" data-id="${route.id}" data-enabled="${route.enabled}">${route.enabled ? "Disable" : "Enable"} route</button>
    </div>
  </article>`).join("") : `<div class="empty">No routes configured.</div>`;
  routeList.querySelectorAll(".edit-route").forEach((button) => {
    button.onclick = () => editRoute(Number(button.dataset.id));
  });
  routeList.querySelectorAll(".route-toggle").forEach((button) => {
    button.onclick = async () => {
      try {
        await api(`/admin/routes/${button.dataset.id}`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: button.dataset.enabled !== "true" })
        });
        await loadAdminData();
        showNotice("Route availability updated.");
      } catch (error) { showNotice(error.message, true); }
    };
  });
  const driverList = document.querySelector("#driver-list");
  driverList.innerHTML = drivers.drivers.length ? drivers.drivers.map((driver) => `<article class="ride">
    <h3>${escapeHtml(driver.full_name)}</h3><p>${escapeHtml(driver.email)} · ${driver.has_vehicle ? "Vehicle added" : "No vehicle"}</p>
    <p><span class="badge ${driver.enabled ? "" : "alert"}">${driver.enabled ? "enabled" : "disabled"}</span></p>
    <button class="secondary driver-toggle" data-id="${driver.id}" data-enabled="${driver.enabled}">${driver.enabled ? "Disable" : "Enable"} access</button>
  </article>`).join("") : `<div class="empty">No driver accounts yet.</div>`;
  driverList.querySelectorAll(".driver-toggle").forEach((button) => {
    button.onclick = async () => {
      try {
        await api(`/admin/drivers/${button.dataset.id}`, {
          method: "PATCH", body: JSON.stringify({ enabled: button.dataset.enabled !== "true" })
        });
        await loadAdminData();
      } catch (error) { showNotice(error.message, true); }
    };
  });
  const issueList = document.querySelector("#issue-list");
  issueList.innerHTML = issues.issues.length ? issues.issues.map((issue) => `<article class="ride">
    <h3>Issue #${issue.id} · ${escapeHtml(issue.reporter)}</h3><p>${escapeHtml(issue.description)}</p>
    <p><span class="badge ${issue.status === "open" ? "alert" : ""}">${escapeHtml(issue.status.replaceAll("_", " "))}</span></p>
    <select class="issue-status" data-id="${issue.id}">
      ${["open", "in_review", "resolved"].map((state) => `<option ${state === issue.status ? "selected" : ""} value="${state}">${state.replaceAll("_", " ")}</option>`).join("")}
    </select>
  </article>`).join("") : `<div class="empty">No issues reported.</div>`;
  issueList.querySelectorAll(".issue-status").forEach((select) => {
    select.onchange = async () => {
      try {
        await api(`/admin/issues/${select.dataset.id}`, {
          method: "PATCH", body: JSON.stringify({ status: select.value })
        });
      } catch (error) { showNotice(error.message, true); }
    };
  });
}

async function editRoute(id) {
  const route = routeCache.find((item) => item.id === id);
  if (!route) return;
  const origin = window.prompt("Pickup point", route.origin);
  if (origin === null) return;
  const destination = window.prompt("Drop-off point", route.destination);
  if (destination === null) return;
  const duration = Number(window.prompt("Duration in minutes", route.duration_minutes));
  const solo = Number(window.prompt("Solo fare in NGN", (route.solo_fare_cents / 100).toFixed(2)));
  const pooled = Number(window.prompt("Pooled fare per seat in NGN", (route.pooled_fare_cents / 100).toFixed(2)));
  if (!duration || !solo || !pooled) return showNotice("All route values must be positive.", true);
  try {
    await api(`/admin/routes/${id}`, {
      method: "PATCH",
      body: JSON.stringify({
        origin, destination, duration_minutes: duration,
        solo_fare_cents: Math.round(solo * 100), pooled_fare_cents: Math.round(pooled * 100)
      })
    });
    await loadAdminData();
    showNotice("Route updated. Existing departures keep their published fare and duration.");
  } catch (error) { showNotice(error.message, true); }
}

async function submitIssue(event) {
  event.preventDefault();
  const values = formData(event.currentTarget);
  const payload = { description: values.description };
  if (values.departure_id) payload.departure_id = Number(values.departure_id);
  try {
    await api("/issues", { method: "POST", body: JSON.stringify(payload) });
    event.currentTarget.reset();
    showNotice("Your issue was sent to the MoveMe team.");
  } catch (error) { showNotice(error.message, true); }
}

document.querySelector("[data-show-register]").onclick = () => {
  document.querySelector("#login-form").classList.add("hidden");
  document.querySelector("#register-form").classList.remove("hidden");
};
document.querySelector("[data-show-login]").onclick = () => {
  document.querySelector("#register-form").classList.add("hidden");
  document.querySelector("#login-form").classList.remove("hidden");
};
document.querySelector("#login-form").onsubmit = async (event) => {
  event.preventDefault();
  try {
    const result = await api("/auth/login", { method: "POST", body: JSON.stringify(formData(event.currentTarget)) });
    sessionStorage.setItem(tokenKey, result.access_token);
    user = result.user;
    sessionStorage.setItem(userKey, JSON.stringify(user));
    await loadRoutes();
    showNotice("");
    render();
  } catch (error) { showNotice(error.message, true); }
};
document.querySelector("#register-form").onsubmit = async (event) => {
  event.preventDefault();
  try {
    const result = await api("/auth/register", { method: "POST", body: JSON.stringify(formData(event.currentTarget)) });
    showNotice("Account created. Sign in to continue.");
    document.querySelector("#register-form").classList.add("hidden");
    document.querySelector("#login-form").classList.remove("hidden");
    document.querySelector("#login-form").elements.email.value = result.user.email;
  } catch (error) { showNotice(error.message, true); }
};

if (user && sessionStorage.getItem(tokenKey)) {
  loadRoutes().then(render).catch((error) => { showNotice(error.message, true); signOut(); });
} else {
  render();
}
