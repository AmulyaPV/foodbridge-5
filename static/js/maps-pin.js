// Lets a donor or NGO detect their location via Geolocation, search via Places,
// drag a map marker, and confirm coordinates + address.
function fbInitPinMap() {
  var mapEl = document.getElementById("fb-pin-map");
  if (!mapEl) {
    return;
  }
  if (typeof google === "undefined" || !google.maps) {
    if (window.fbShowMapsError) {
      window.fbShowMapsError("Google Maps could not be loaded. You can still enter your address manually.");
    }
    return;
  }

  var latInput = document.querySelector('input[name="latitude"]');
  var lngInput = document.querySelector('input[name="longitude"]');
  var addressInput = document.querySelector('[name="address"]');
  var cityInput = document.querySelector('[name="city"]');
  var stateInput = document.querySelector('[name="state"]');
  var postalInput = document.querySelector('[name="postal_code"]');
  var placeIdInput = document.querySelector('[name="google_place_id"]');
  var coordsReadout = document.getElementById("fb-pin-coords");
  var geoStatus = document.getElementById("fb-geo-status");
  var geoBtn = document.querySelector("[data-geolocate-pin]");

  if (!latInput || !lngInput) {
    return;
  }

  var hasPin = !!(latInput.value && lngInput.value);
  var start = {
    lat: parseFloat(latInput.value) || 12.9716,
    lng: parseFloat(lngInput.value) || 77.5946,
  };

  mapEl.textContent = "";
  var map = new google.maps.Map(mapEl, {
    center: start,
    zoom: hasPin ? 15 : 12,
    gestureHandling: "cooperative",
  });
  var marker = new google.maps.Marker({
    position: start,
    map: map,
    draggable: true,
    visible: hasPin,
  });
  var geocoder = google.maps.Geocoder ? new google.maps.Geocoder() : null;

  function showGeoStatus(message, level) {
    if (!geoStatus) return;
    geoStatus.className = "alert alert-" + (level || "info") + " py-2 px-3 small mt-2 mb-0";
    geoStatus.textContent = message;
    geoStatus.style.display = "block";
  }

  function updateCoordsReadout(lat, lng) {
    if (!coordsReadout) return;
    coordsReadout.innerHTML =
      "Confirmed pin: <b>" + Number(lat).toFixed(6) + ", " + Number(lng).toFixed(6) + "</b>";
  }

  function fillAddressComponents(components, formattedAddress, placeId) {
    if (formattedAddress && addressInput && !addressInput.dataset.userLocked) {
      addressInput.value = formattedAddress;
    }
    if (placeId && placeIdInput) {
      placeIdInput.value = placeId;
    }
    if (!Array.isArray(components)) return;
    var city = "";
    var state = "";
    var postal = "";
    components.forEach(function (comp) {
      var types = comp.types || [];
      if (!city && (types.indexOf("locality") !== -1 || types.indexOf("sublocality_level_1") !== -1)) {
        city = comp.long_name;
      }
      if (!state && types.indexOf("administrative_area_level_1") !== -1) {
        state = comp.long_name;
      }
      if (!postal && types.indexOf("postal_code") !== -1) {
        postal = comp.long_name;
      }
    });
    if (cityInput && city) cityInput.value = city;
    if (stateInput && state) stateInput.value = state;
    if (postalInput && postal) postalInput.value = postal;
  }

  function reverseGeocode(latLng) {
    if (!geocoder) return;
    geocoder.geocode({ location: latLng }, function (results, status) {
      if (status === "OK" && results && results[0]) {
        fillAddressComponents(results[0].address_components, results[0].formatted_address, results[0].place_id);
      }
    });
  }

  function setPosition(latLng, shouldReverseGeocode) {
    var lat = typeof latLng.lat === "function" ? latLng.lat() : latLng.lat;
    var lng = typeof latLng.lng === "function" ? latLng.lng() : latLng.lng;
    latInput.value = Number(lat).toFixed(6);
    lngInput.value = Number(lng).toFixed(6);
    marker.setPosition({ lat: lat, lng: lng });
    marker.setVisible(true);
    updateCoordsReadout(lat, lng);
    if (shouldReverseGeocode) {
      reverseGeocode({ lat: lat, lng: lng });
    }
  }

  map.addListener("click", function (event) {
    setPosition(event.latLng, true);
    showGeoStatus("Pin placed. Drag to adjust, then save to confirm.", "success");
  });

  marker.addListener("dragend", function () {
    setPosition(marker.getPosition(), true);
    showGeoStatus("Pin moved. Save to confirm your updated coordinates.", "success");
  });

  if (addressInput && google.maps.places) {
    var autocomplete = new google.maps.places.Autocomplete(addressInput);
    autocomplete.bindTo("bounds", map);
    autocomplete.addListener("place_changed", function () {
      var place = autocomplete.getPlace();
      if (place.geometry && place.geometry.location) {
        map.setCenter(place.geometry.location);
        map.setZoom(16);
        setPosition(place.geometry.location, false);
        fillAddressComponents(place.address_components, place.formatted_address, place.place_id);
        showGeoStatus("Location selected from search. Drag pin if needed, then confirm.", "success");
      } else {
        showGeoStatus("No coordinates found for that address. Try selecting a suggestion or click the map.", "warning");
      }
    });
  }

  if (geoBtn) {
    geoBtn.addEventListener("click", function () {
      if (!navigator.geolocation) {
        showGeoStatus("Geolocation is not supported by your browser. Search your address or click the map.", "warning");
        return;
      }
      geoBtn.disabled = true;
      showGeoStatus("Detecting your current location...", "info");
      navigator.geolocation.getCurrentPosition(
        function (pos) {
          geoBtn.disabled = false;
          var latLng = { lat: pos.coords.latitude, lng: pos.coords.longitude };
          map.setCenter(latLng);
          map.setZoom(16);
          setPosition(latLng, true);
          showGeoStatus("Current location detected. Drag the marker if needed, then confirm.", "success");
        },
        function (err) {
          geoBtn.disabled = false;
          if (err.code === err.PERMISSION_DENIED) {
            showGeoStatus("Location permission denied. Enable browser location access or search/click the map.", "warning");
          } else if (err.code === err.TIMEOUT) {
            showGeoStatus("Location request timed out. Please try again or search your address manually.", "warning");
          } else {
            showGeoStatus("Could not determine your location. Please search your address or click the map.", "warning");
          }
        },
        { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 }
      );
    });
  }
}
