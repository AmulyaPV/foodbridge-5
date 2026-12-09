// Polls active NGO requests every 12s for live status & timeline updates,
// and draws the combined donor pickup + NGO destination map on listing detail.
(function () {
  "use strict";

  var pollTimer = null;

  function updateTimelineBox(box, res) {
    var reqId = box.getAttribute("data-request-id");
    var badge = document.getElementById("ngo-req-status-" + reqId);
    if (badge && res.request_status_display) {
      var innerBadge = badge.querySelector(".fb-badge");
      if (innerBadge) {
        innerBadge.textContent = res.request_status_display;
      } else {
        badge.textContent = res.request_status_display;
      }
    }

    var timelineEl = box.querySelector(".fb-timeline-list");
    if (!timelineEl || !Array.isArray(res.timeline)) return;
    timelineEl.innerHTML = "";
    res.timeline.slice().reverse().forEach(function (entry) {
      var li = document.createElement("li");
      var strong = document.createElement("strong");
      strong.textContent = entry.new_status_display || entry.new_status;
      var meta = document.createElement("span");
      meta.className = "text-muted small ms-2";
      var txt = entry.timestamp_human + " · " + (entry.actor || "System");
      if (entry.latitude !== null && entry.longitude !== null) {
        txt += " · (" + Number(entry.latitude).toFixed(4) + ", " + Number(entry.longitude).toFixed(4) + ")";
      }
      meta.textContent = txt;
      li.appendChild(strong);
      li.appendChild(meta);
      if (entry.note) {
        var note = document.createElement("div");
        note.className = "small text-muted";
        note.textContent = entry.note;
        li.appendChild(note);
      }
      timelineEl.appendChild(li);
    });
  }

  function pollAll() {
    if (document.hidden) return;
    document.querySelectorAll("[data-ngo-tracking-poll]").forEach(function (box) {
      var reqId = box.getAttribute("data-request-id");
      window.fbFetch("/api/requests/" + reqId + "/tracking/status/")
        .then(function (res) { updateTimelineBox(box, res); })
        .catch(function () {});
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var boxes = document.querySelectorAll("[data-ngo-tracking-poll]");
    if (boxes.length) {
      pollAll();
      pollTimer = setInterval(pollAll, 12000);
    }

    // Attach optional real geolocation to status forms when the user checks "Include my current GPS"
    document.querySelectorAll("form[data-capture-gps]").forEach(function (form) {
      form.addEventListener("submit", function (e) {
        var checkbox = form.querySelector("[data-gps-opt-in]");
        if (!checkbox || !checkbox.checked || !navigator.geolocation) return;
        if (form.dataset.gpsCaptured === "1") return;
        e.preventDefault();
        navigator.geolocation.getCurrentPosition(
          function (pos) {
            var latEl = form.querySelector('input[name="latitude"]');
            var lngEl = form.querySelector('input[name="longitude"]');
            if (latEl) latEl.value = pos.coords.latitude.toFixed(6);
            if (lngEl) lngEl.value = pos.coords.longitude.toFixed(6);
            form.dataset.gpsCaptured = "1";
            form.submit();
          },
          function () {
            form.dataset.gpsCaptured = "1";
            form.submit();
          },
          { enableHighAccuracy: true, timeout: 4000 }
        );
      });
    });
  });

  window.addEventListener("beforeunload", function () {
    if (pollTimer) clearInterval(pollTimer);
  });
})();

// Combined Donor Pickup + NGO Destination map for listing detail
function fbInitDetailMap() {
  var mapEl = document.getElementById("fb-detail-map");
  var cfg = window.FB_DETAIL_MAP;
  if (!mapEl || !cfg) return;
  if (typeof google === "undefined" || !google.maps) {
    if (window.fbShowMapsError) {
      window.fbShowMapsError("Google Maps could not be loaded.");
    }
    return;
  }

  var hasHotel = cfg.hotelLat !== null && cfg.hotelLng !== null;
  var hasNgo = cfg.ngoLat !== null && cfg.ngoLng !== null;
  if (!hasHotel && !hasNgo) return;

  var center = hasHotel ? { lat: cfg.hotelLat, lng: cfg.hotelLng } : { lat: cfg.ngoLat, lng: cfg.ngoLng };
  var map = new google.maps.Map(mapEl, {
    center: center,
    zoom: 13,
    gestureHandling: "cooperative"
  });
  var bounds = new google.maps.LatLngBounds();

  if (hasHotel) {
    var hMarker = new google.maps.Marker({
      position: { lat: cfg.hotelLat, lng: cfg.hotelLng },
      map: map,
      title: (cfg.hotelName || "Donor") + " (Pickup)",
      icon: "https://maps.google.com/mapfiles/ms/icons/red-dot.png"
    });
    bounds.extend(hMarker.getPosition());
  }

  if (hasNgo) {
    var nMarker = new google.maps.Marker({
      position: { lat: cfg.ngoLat, lng: cfg.ngoLng },
      map: map,
      title: (cfg.ngoName || "Your location") + " (Destination)",
      icon: "https://maps.google.com/mapfiles/ms/icons/green-dot.png"
    });
    bounds.extend(nMarker.getPosition());
  }

  if (hasHotel && hasNgo) {
    map.fitBounds(bounds);
    var directionsService = new google.maps.DirectionsService();
    var directionsRenderer = new google.maps.DirectionsRenderer({ map: map, suppressMarkers: true });
    directionsService.route(
      {
        origin: { lat: cfg.ngoLat, lng: cfg.ngoLng },
        destination: { lat: cfg.hotelLat, lng: cfg.hotelLng },
        travelMode: google.maps.TravelMode.DRIVING
      },
      function (result, status) {
        if (status === google.maps.DirectionsStatus.OK) {
          directionsRenderer.setDirections(result);
          var leg = result.routes[0].legs[0];
          var badge = document.getElementById("fb-detail-route-info");
          if (badge) {
            badge.textContent = leg.distance.text + " · " + leg.duration.text + " drive";
          }
        }
      }
    );
  }
}
