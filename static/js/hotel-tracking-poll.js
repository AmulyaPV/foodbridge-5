// Hotel Dashboard AJAX Polling for Status Timeline and Live Incoming Recipient GPS (every 10s)
(function () {
  "use strict";

  var maps = {};
  var liveMarkers = {};
  var hotelMarkers = {};
  var savedNgoMarkers = {};
  var pollInterval = null;

  window.fbInitHotelTrackingMaps = function () {
    pollAllActive();
  };

  function renderTimeline(box, timeline) {
    var listEl = box.querySelector(".fb-timeline-list");
    if (!listEl || !Array.isArray(timeline)) return;
    listEl.innerHTML = "";
    timeline.slice().reverse().forEach(function (entry) {
      var li = document.createElement("li");
      var strong = document.createElement("strong");
      strong.textContent = entry.new_status_display || entry.new_status;
      var meta = document.createElement("span");
      meta.className = "text-muted small ms-2";
      var metaText = entry.timestamp_human + " · " + (entry.actor || "System");
      if (entry.latitude !== null && entry.longitude !== null) {
        metaText += " · (" + Number(entry.latitude).toFixed(4) + ", " + Number(entry.longitude).toFixed(4) + ")";
      }
      meta.textContent = metaText;
      li.appendChild(strong);
      li.appendChild(meta);
      if (entry.note) {
        var note = document.createElement("div");
        note.className = "small text-muted";
        note.textContent = entry.note;
        li.appendChild(note);
      }
      listEl.appendChild(li);
    });
  }

  function updateCard(box, data) {
    var reqId = box.getAttribute("data-request-id");
    var card = document.getElementById("req-card-" + reqId);
    if (card && data.request_status_display) {
      var reqBadge = card.querySelector(".req-live-status");
      if (reqBadge) {
        var innerReqBadge = reqBadge.querySelector(".fb-badge");
        if (innerReqBadge) {
          innerReqBadge.textContent = data.request_status_display;
        } else {
          reqBadge.textContent = data.request_status_display;
        }
      }
    }

    renderTimeline(box, data.timeline);

    var badge = box.querySelector(".trk-status-badge");
    var distEta = box.querySelector(".trk-dist-eta");
    var lastUp = box.querySelector(".trk-last-update");
    var mapEl = document.getElementById("hotel-map-" + reqId);

    if (badge) {
      if (data.active) {
        badge.textContent = data.status_display || "Active";
        badge.className = data.is_stale ? "badge bg-warning text-dark me-2 trk-status-badge" : "badge bg-success me-2 trk-status-badge";
      } else {
        badge.textContent = "Status Only (No Live GPS)";
        badge.className = "badge bg-secondary me-2 trk-status-badge";
      }
    }

    if (distEta) {
      if (data.has_live_location && data.distance_meters !== null) {
        var d = data.distance_meters > 1000 ? (data.distance_meters / 1000).toFixed(1) + " km" : data.distance_meters + " m";
        distEta.textContent = d + " away (live GPS)";
      } else {
        distEta.textContent = "Live GPS not shared — showing status updates";
      }
    }

    if (lastUp) {
      lastUp.textContent = data.last_updated_human ? ("Updated " + data.last_updated_human + (data.is_stale ? " (stale)" : "")) : "";
    }

    if (!mapEl) return;
    if (!data.has_live_location && data.hotel_lat === null && data.recipient_lat === null) {
      mapEl.style.display = "none";
      return;
    }

    if (typeof google === "undefined" || !google.maps) {
      return;
    }

    if (data.has_live_location || (data.hotel_lat !== null && data.recipient_lat !== null)) {
      mapEl.style.display = "block";
      var center = data.has_live_location
        ? { lat: data.latitude, lng: data.longitude }
        : (data.hotel_lat !== null ? { lat: data.hotel_lat, lng: data.hotel_lng } : { lat: data.recipient_lat, lng: data.recipient_lng });

      if (!maps[reqId]) {
        maps[reqId] = new google.maps.Map(mapEl, {
          center: center,
          zoom: 13,
          gestureHandling: "cooperative"
        });
      }

      var bounds = new google.maps.LatLngBounds();
      var points = 0;

      if (data.hotel_lat !== null && data.hotel_lng !== null) {
        var hPos = { lat: data.hotel_lat, lng: data.hotel_lng };
        if (!hotelMarkers[reqId]) {
          hotelMarkers[reqId] = new google.maps.Marker({
            position: hPos,
            map: maps[reqId],
            title: (data.hotel_name || "Your Kitchen") + " (Pickup)",
            icon: "https://maps.google.com/mapfiles/ms/icons/red-dot.png"
          });
        }
        bounds.extend(hotelMarkers[reqId].getPosition());
        points += 1;
      }

      if (data.recipient_lat !== null && data.recipient_lng !== null) {
        var rPos = { lat: data.recipient_lat, lng: data.recipient_lng };
        if (!savedNgoMarkers[reqId]) {
          savedNgoMarkers[reqId] = new google.maps.Marker({
            position: rPos,
            map: maps[reqId],
            title: (data.recipient_name || "Recipient") + " (Saved Destination)",
            icon: "https://maps.google.com/mapfiles/ms/icons/green-dot.png"
          });
        }
        bounds.extend(savedNgoMarkers[reqId].getPosition());
        points += 1;
      }

      if (data.has_live_location && data.latitude !== null && data.longitude !== null) {
        var livePos = new google.maps.LatLng(data.latitude, data.longitude);
        if (!liveMarkers[reqId]) {
          liveMarkers[reqId] = new google.maps.Marker({
            position: livePos,
            map: maps[reqId],
            title: (data.recipient_name || "Recipient") + " (Live GPS)",
            icon: "https://maps.google.com/mapfiles/ms/icons/blue-dot.png"
          });
        } else {
          liveMarkers[reqId].setPosition(livePos);
        }
        bounds.extend(livePos);
        points += 1;
      }

      if (points > 1) {
        maps[reqId].fitBounds(bounds);
      } else if (points === 1) {
        maps[reqId].setCenter(bounds.getCenter());
      }
    } else {
      mapEl.style.display = "none";
    }
  }

  function pollSingle(box) {
    var reqId = box.getAttribute("data-request-id");
    var url = "/api/requests/" + reqId + "/tracking/status/";
    window.fbFetch(url).then(function (data) {
      updateCard(box, data);
    }).catch(function () {});
  }

  function pollAllActive() {
    if (document.hidden) return;
    var boxes = document.querySelectorAll(".hotel-live-tracking-box");
    boxes.forEach(pollSingle);
  }

  document.addEventListener("DOMContentLoaded", function () {
    pollAllActive();
    pollInterval = setInterval(pollAllActive, 10000);
  });

  window.addEventListener("beforeunload", function () {
    if (pollInterval) clearInterval(pollInterval);
  });
})();
