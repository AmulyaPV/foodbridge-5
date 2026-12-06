// Directions, Live GPS Tracking & Status Timeline Polling Client Module
(function () {
  "use strict";

  var data = window.FB_PICKUP_DATA || {};
  var map, directionsService, directionsRenderer;
  var userMarker, hotelMarker, ngoSavedMarker;
  var watchId = null;
  var wakeLock = null;
  var pollInterval = null;
  var lastLat = null, lastLng = null;

  var banner = document.getElementById("fb-privacy-banner");
  var startBtn = document.getElementById("btn-start-journey");
  var stopBtn = document.getElementById("btn-stop-sharing");
  var getDirectionsBtn = document.getElementById("btn-get-directions");
  var statusBox = document.getElementById("gps-status-box");
  var statusLabel = document.getElementById("gps-status-label");
  var lastUpdateLabel = document.getElementById("gps-last-update");
  var statsBadge = document.getElementById("route-stats");
  var timelineList = document.getElementById("ngo-status-timeline");
  var currentStatusBadge = document.getElementById("req-current-status");

  function showGpsMessage(text, badgeClass) {
    if (statusBox) statusBox.style.display = "block";
    if (statusLabel) {
      statusLabel.className = "badge " + (badgeClass || "bg-secondary");
      statusLabel.textContent = text;
    }
  }

  // ---- Initialize Directions Map --------------------------------------------
  window.fbInitDirectionsMap = function () {
    var mapEl = document.getElementById("directions-map");
    if (!mapEl) return;
    if (typeof google === "undefined" || !google.maps) {
      if (window.fbShowMapsError) {
        window.fbShowMapsError("Google Maps could not be loaded. Use the external Google Maps link.");
      }
      return;
    }

    var hasHotelPin = data.hotelLat !== null && data.hotelLng !== null;
    var hasNgoPin = data.recipientLat !== null && data.recipientLng !== null;
    var centerPos = hasHotelPin
      ? { lat: data.hotelLat, lng: data.hotelLng }
      : (hasNgoPin ? { lat: data.recipientLat, lng: data.recipientLng } : { lat: 12.9716, lng: 77.5946 });

    map = new google.maps.Map(mapEl, {
      center: centerPos,
      zoom: 13,
      gestureHandling: "cooperative"
    });

    directionsService = new google.maps.DirectionsService();
    directionsRenderer = new google.maps.DirectionsRenderer({
      map: map,
      suppressMarkers: true
    });

    var bounds = new google.maps.LatLngBounds();

    if (hasHotelPin) {
      hotelMarker = new google.maps.Marker({
        position: { lat: data.hotelLat, lng: data.hotelLng },
        map: map,
        title: (data.hotelName || "Donor") + " (Pickup)",
        icon: "https://maps.google.com/mapfiles/ms/icons/red-dot.png"
      });
      bounds.extend(hotelMarker.getPosition());
    }

    if (hasNgoPin) {
      ngoSavedMarker = new google.maps.Marker({
        position: { lat: data.recipientLat, lng: data.recipientLng },
        map: map,
        title: (data.recipientName || "Your NGO") + " (Saved Destination)",
        icon: "https://maps.google.com/mapfiles/ms/icons/green-dot.png"
      });
      bounds.extend(ngoSavedMarker.getPosition());
    }

    if (hasHotelPin && hasNgoPin) {
      map.fitBounds(bounds);
      calculateRoute(new google.maps.LatLng(data.recipientLat, data.recipientLng));
    } else if (!hasHotelPin) {
      if (statsBadge) statsBadge.textContent = "Donor pin missing — use address or Google Maps link";
    }

    if (data.hasActiveSession) {
      startWatching();
    }
  };

  // ---- Route Calculation ----------------------------------------------------
  function calculateRoute(origin) {
    if (!directionsService || !directionsRenderer || data.hotelLat === null || data.hotelLng === null) {
      if (statsBadge) statsBadge.textContent = "External Maps link ready";
      return;
    }

    var dest = new google.maps.LatLng(data.hotelLat, data.hotelLng);
    directionsService.route(
      {
        origin: origin,
        destination: dest,
        travelMode: google.maps.TravelMode.DRIVING
      },
      function (result, status) {
        if (status === google.maps.DirectionsStatus.OK) {
          directionsRenderer.setDirections(result);
          var leg = result.routes[0].legs[0];
          if (statsBadge) {
            statsBadge.textContent = leg.distance.text + " · " + leg.duration.text + " drive";
          }
        } else {
          if (statsBadge) statsBadge.textContent = "Route preview unavailable";
        }
      }
    );
  }

  // ---- Geolocation & Live Journey -------------------------------------------
  function requestWakeLock() {
    if ("wakeLock" in navigator && !wakeLock) {
      navigator.wakeLock.request("screen").then(function (lock) {
        wakeLock = lock;
      }).catch(function () {});
    }
  }

  function releaseWakeLock() {
    if (wakeLock) {
      wakeLock.release().then(function () { wakeLock = null; }).catch(function () {});
    }
  }

  function sendLocation(lat, lng, accuracy) {
    if (lastLat !== null && lastLng !== null) {
      var d = Math.hypot(lat - lastLat, lng - lastLng);
      if (d < 0.0001) return;
    }
    lastLat = lat;
    lastLng = lng;

    window.fbFetch(data.updateLocationUrl, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ latitude: lat, longitude: lng, accuracy: accuracy })
    }).then(function () {
      showGpsMessage("Live Sharing", "bg-success");
      if (lastUpdateLabel) {
        lastUpdateLabel.textContent = new Date().toLocaleTimeString();
      }
    }).catch(function () {
      showGpsMessage("Retrying...", "bg-warning text-dark");
    });
  }

  function startWatching() {
    if (!navigator.geolocation) {
      showGpsMessage("Geolocation unsupported by this browser", "bg-warning text-dark");
      return;
    }
    requestWakeLock();
    if (banner) banner.style.display = "flex";
    if (startBtn) startBtn.disabled = true;
    showGpsMessage("Requesting GPS permission...", "bg-info text-dark");

    watchId = navigator.geolocation.watchPosition(
      function (pos) {
        var lat = pos.coords.latitude;
        var lng = pos.coords.longitude;
        if (typeof google !== "undefined" && google.maps && map) {
          var userLatLng = new google.maps.LatLng(lat, lng);
          if (!userMarker) {
            userMarker = new google.maps.Marker({
              position: userLatLng,
              map: map,
              title: "Your live GPS location",
              icon: "https://maps.google.com/mapfiles/ms/icons/blue-dot.png"
            });
          } else {
            userMarker.setPosition(userLatLng);
          }
          calculateRoute(userLatLng);
        }
        sendLocation(lat, lng, pos.coords.accuracy);
      },
      function (err) {
        if (err.code === err.PERMISSION_DENIED) {
          showGpsMessage("Location permission denied (status updates only)", "bg-warning text-dark");
        } else if (err.code === err.TIMEOUT) {
          showGpsMessage("GPS signal timed out (status updates only)", "bg-warning text-dark");
        } else {
          showGpsMessage("GPS unavailable (status updates only)", "bg-danger");
        }
      },
      {
        enableHighAccuracy: true,
        maximumAge: 10000,
        timeout: 10000
      }
    );
  }

  function stopWatching() {
    if (watchId !== null) {
      navigator.geolocation.clearWatch(watchId);
      watchId = null;
    }
    releaseWakeLock();
    if (banner) banner.style.display = "none";
    if (startBtn) startBtn.disabled = false;
    showGpsMessage("Sharing stopped", "bg-secondary");

    window.fbFetch(data.stopTrackingUrl, {
      method: "POST"
    }).catch(function () {});
  }

  // ---- Timeline Polling (every 12s) -----------------------------------------
  function renderTimeline(timeline) {
    if (!timelineList || !Array.isArray(timeline)) return;
    timelineList.innerHTML = "";
    if (!timeline.length) {
      var empty = document.createElement("li");
      empty.className = "text-muted small";
      empty.textContent = "No status events recorded yet.";
      timelineList.appendChild(empty);
      return;
    }
    timeline.forEach(function (item) {
      var li = document.createElement("li");
      var strong = document.createElement("strong");
      strong.textContent = item.new_status_display || item.new_status;
      var meta = document.createElement("span");
      meta.className = "text-muted small ms-2";
      var txt = item.timestamp_human + " · " + (item.actor || "System");
      if (item.latitude !== null && item.longitude !== null) {
        txt += " · GPS (" + Number(item.latitude).toFixed(4) + ", " + Number(item.longitude).toFixed(4) + ")";
      }
      meta.textContent = txt;
      li.appendChild(strong);
      li.appendChild(meta);
      if (item.note) {
        var noteEl = document.createElement("div");
        noteEl.className = "small text-muted";
        noteEl.textContent = item.note;
        li.appendChild(noteEl);
      }
      timelineList.appendChild(li);
    });
  }

  function pollStatus() {
    if (document.hidden || !data.trackingStatusUrl) return;
    window.fbFetch(data.trackingStatusUrl).then(function (res) {
      if (currentStatusBadge && res.request_status_display) {
        currentStatusBadge.textContent = res.request_status_display;
      }
      if (res.timeline) {
        renderTimeline(res.timeline);
      }
    }).catch(function () {});
  }

  document.addEventListener("visibilitychange", function () {
    if (document.hidden && watchId !== null) {
      showGpsMessage("Location update delayed (backgrounded)", "bg-warning text-dark");
    }
  });

  if (startBtn) {
    startBtn.addEventListener("click", function () {
      window.fbFetch(data.startTrackingUrl, { method: "POST" })
        .then(function () {
          startWatching();
        })
        .catch(function (err) {
          showGpsMessage("Could not start tracking: " + err.message, "bg-danger");
        });
    });
  }

  if (stopBtn) {
    stopBtn.addEventListener("click", stopWatching);
  }

  if (getDirectionsBtn) {
    getDirectionsBtn.addEventListener("click", function () {
      if (!navigator.geolocation) {
        if (data.recipientLat !== null && data.recipientLng !== null && typeof google !== "undefined") {
          calculateRoute(new google.maps.LatLng(data.recipientLat, data.recipientLng));
        } else {
          showGpsMessage("Geolocation unsupported; open external Google Maps link.", "bg-warning text-dark");
        }
        return;
      }
      navigator.geolocation.getCurrentPosition(
        function (pos) {
          if (typeof google !== "undefined") {
            var userLatLng = new google.maps.LatLng(pos.coords.latitude, pos.coords.longitude);
            calculateRoute(userLatLng);
          }
        },
        function () {
          if (data.recipientLat !== null && data.recipientLng !== null && typeof google !== "undefined") {
            calculateRoute(new google.maps.LatLng(data.recipientLat, data.recipientLng));
          } else {
            showGpsMessage("Location permission denied; showing status only.", "bg-warning text-dark");
          }
        },
        { enableHighAccuracy: true, timeout: 10000 }
      );
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    if (data.trackingStatusUrl) {
      pollStatus();
      pollInterval = setInterval(pollStatus, 12000);
    }
  });

  window.addEventListener("beforeunload", function () {
    if (pollInterval) clearInterval(pollInterval);
  });
})();
