// Shared helper for every DeskHive page that calls the API.
//
// authFetch(url, options) works like fetch(), but:
//   1. it always attaches the newest access token from localStorage;
//   2. if the server answers 401 (the access token expired), it uses the
//      refresh token to get a new access token ONCE, then retries the request;
//   3. if that also fails, the user really is logged out: clear the tokens
//      and go back to the login page.
// So users are no longer thrown out every time the short-lived access token ends.

async function refreshAccessToken() {
    const refresh = localStorage.getItem("refresh");
    if (!refresh) {
        return false;
    }
    const response = await fetch("/api/token/refresh/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh: refresh })
    });
    if (!response.ok) {
        return false;
    }
    const data = await response.json();
    localStorage.setItem("access", data.access);
    return true;
}

function withToken(options) {
    const opts = Object.assign({}, options || {});
    opts.headers = Object.assign({}, opts.headers || {}, {
        "Authorization": "Bearer " + localStorage.getItem("access")
    });
    return opts;
}

async function authFetch(url, options) {
    let response = await fetch(url, withToken(options));
    if (response.status === 401 && await refreshAccessToken()) {
        response = await fetch(url, withToken(options));   // retry once
    }
    if (response.status === 401) {
        localStorage.removeItem("access");
        localStorage.removeItem("refresh");
        window.location.href = "/";
    }
    return response;
}
