import XCTest
@testable import oldphonedeck

final class LinksTests: XCTestCase {
    let links = Links(ip: "192.168.1.20", port: 8045, token: "abc23")

    func testPhoneLinksUseLanIPAndPortLayout() {
        XCTAssertEqual(links.deck, "http://192.168.1.20:8045/#k=abc23")
        XCTAssertEqual(links.secureDeck, "https://192.168.1.20:8047/#k=abc23")   // HTTPS = port + 2
        XCTAssertEqual(links.profile, "http://192.168.1.20:8045/oldphonedeck.mobileconfig")
    }

    func testCameraLinkIsLocalOnlyForOBS() {
        XCTAssertEqual(links.camera, "http://localhost:8045/camera.mjpg?k=abc23")
    }

    func testFormParsingDecodesEditorPayload() {
        // The app editor posts newline-separated paths; "+" means space in form encoding.
        let p = HTTPRequest.parseForm("paths=%2FApplications%2FSafari.app%0A%2FApplications%2FNotes.app&text=hi+there")
        XCTAssertEqual(p["paths"], "/Applications/Safari.app\n/Applications/Notes.app")
        XCTAssertEqual(p["text"], "hi there")
    }
}
