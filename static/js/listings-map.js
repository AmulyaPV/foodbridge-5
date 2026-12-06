// Draws donor pickup markers (window.FB_LISTINGS) and the NGO's saved location (window.FB_NGO_PIN).
function fbInitListingsMap() {
  var mapEl = document.getElementById("fb-listings-map");
  if (!mapEl) {
    return;
  }
  if (typeof google === "undefined" || !google.maps) {
    if (window.fbShowMapsError) {
      window.fbShowMapsError("Google Maps could not be loaded.");
    }
    return;
  }

  var points = window.FB_LISTINGS || [];
  var ngoPin = window.FB_NGO_PIN || null;
  var center = points.length
    ? { lat: points[0].lat, lng: points[0].lng }
    : (ngoPin ? { lat: ngoPin.lat, lng: ngoPin.lng } : { lat: 12.9716, lng: 77.5946 });

  var map = new google.maps.Map(mapEl, {
    center: center,
    zoom: 12,
    gestureHandling: "cooperative",
  });
  var bounds = new google.maps.LatLngBounds();
  var markerCount = 0;

  if (ngoPin && ngoPin.lat != null && ngoPin.lng != null) {
    var ngoPos = { lat: ngoPin.lat, lng: ngoPin.lng };
    var ngoMarker = new google.maps.Marker({
      position: ngoPos,
      map: map,
      title: ngoPin.name || "Your saved location",
      icon: "https://maps.google.com/mapfiles/ms/icons/green-dot.png",
    });
    var ngoBox = document.createElement("div");
    var ngoTitle = document.createElement("strong");
    ngoTitle.textContent = (ngoPin.name || "Your NGO") + " (Saved Destination)";
    ngoBox.appendChild(ngoTitle);
    var ngoInfo = new google.maps.InfoWindow({ content: ngoBox });
    ngoMarker.addListener("click", function () {
      ngoInfo.open(map, ngoMarker);
    });
    bounds.extend(ngoMarker.getPosition());
    markerCount += 1;
  }

  points.forEach(function (point) {
    var marker = new google.maps.Marker({
      position: { lat: point.lat, lng: point.lng },
      map: map,
      title: point.name,
      icon: "https://maps.google.com/mapfiles/ms/icons/red-dot.png",
    });
    var box = document.createElement("div");
    var strong = document.createElement("strong");
    strong.textContent = point.name;
    box.appendChild(strong);
    if (point.servings != null) {
      var meta = document.createElement("div");
      meta.textContent = point.servings + " servings left";
      box.appendChild(meta);
    }
    var link = document.createElement("a");
    link.href = point.url;
    link.textContent = "View and request";
    box.appendChild(link);
    var info = new google.maps.InfoWindow({ content: box });
    marker.addListener("click", function () {
      info.open(map, marker);
    });
    bounds.extend(marker.getPosition());
    markerCount += 1;
  });

  if (markerCount > 1) {
    map.fitBounds(bounds);
  } else if (markerCount === 1) {
    map.setCenter(bounds.getCenter());
    map.setZoom(14);
  }
}
