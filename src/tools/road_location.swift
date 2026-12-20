import AppKit
import CoreLocation
import Foundation

final class LocationRequest: NSObject, CLLocationManagerDelegate {
    private let manager = CLLocationManager()
    private var askedForPermission = false
    private var requested = false

    func start() {
        guard CLLocationManager.locationServicesEnabled() else {
            finish(["status": "location_services_disabled"])
        }
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyHundredMeters
        advance()
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        advance()
    }

    private func advance() {
        switch manager.authorizationStatus {
        case .notDetermined:
            guard !askedForPermission else { return }
            askedForPermission = true
            manager.requestWhenInUseAuthorization()
        case .authorizedAlways, .authorizedWhenInUse:
            guard !requested else { return }
            requested = true
            manager.requestLocation()
        case .restricted, .denied:
            finish(["status": "permission_denied"])
        @unknown default:
            finish(["status": "location_unavailable"])
        }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let location = locations.last, location.horizontalAccuracy >= 0 else {
            finish(["status": "location_unavailable"])
        }
        finish([
            "status": "ok",
            "lat": location.coordinate.latitude,
            "lon": location.coordinate.longitude,
            "accuracy_m": location.horizontalAccuracy,
            "timestamp": location.timestamp.timeIntervalSince1970,
        ])
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        finish(["status": "location_unavailable"])
    }
}

func finish(_ value: [String: Any]) -> Never {
    let data = try! JSONSerialization.data(withJSONObject: value)
    print(String(decoding: data, as: UTF8.self))
    exit(EXIT_SUCCESS)
}

if CommandLine.arguments.contains("--check") {
    finish([
        "status": "ok",
        "bundle_id": Bundle.main.bundleIdentifier ?? "",
        "location_services_enabled": CLLocationManager.locationServicesEnabled(),
        "authorization_status": CLLocationManager().authorizationStatus.rawValue,
    ])
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let request = LocationRequest()
DispatchQueue.main.async { request.start() }
DispatchQueue.main.asyncAfter(deadline: .now() + 40) { finish(["status": "location_timeout"]) }
app.run()
