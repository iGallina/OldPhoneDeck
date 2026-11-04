import AppKit
import ServiceManagement

/// The URLs the phone (and OBS) use. One source for the terminal banner and the menu bar.
struct Links {
    let ip: String
    let port: UInt16
    let token: String

    var deck: String { "http://\(ip):\(port)/#k=\(token)" }
    var secureDeck: String { "https://\(ip):\(port + 2)/#k=\(token)" }
    var profile: String { "http://\(ip):\(port)/oldphonedeck.mobileconfig" }
    var camera: String { "http://localhost:\(port)/camera.mjpg?k=\(token)" }
}

/// Menu bar icon: copy the phone links, open the settings folder, launch at login, quit.
final class StatusMenu: NSObject {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let links: Links
    private let https: Bool
    private let loginItem = NSMenuItem(title: "Open at Login", action: #selector(toggleLogin), keyEquivalent: "")

    init(links: Links, https: Bool) {
        self.links = links
        self.https = https
        super.init()
        let img = NSImage(systemSymbolName: "iphone.landscape", accessibilityDescription: "OldPhoneDeck")
        img?.isTemplate = true
        item.button?.image = img
        item.button?.toolTip = "OldPhoneDeck: \(links.deck)"

        let menu = NSMenu()
        let header = NSMenuItem(title: "OldPhoneDeck on \(links.ip):\(links.port)", action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)
        menu.addItem(.separator())
        add(menu, "Copy Phone Link", #selector(copyDeck), "c")
        if https {
            add(menu, "Copy Secure Link (voice, camera, mic)", #selector(copySecure), "")
            add(menu, "Copy Certificate Profile Link", #selector(copyProfile), "")
        }
        add(menu, "Copy OBS Camera Link", #selector(copyCamera), "")
        menu.addItem(.separator())
        add(menu, "Open Settings Folder", #selector(openSettings), "")
        loginItem.target = self
        menu.addItem(loginItem)
        menu.addItem(.separator())
        add(menu, "Quit OldPhoneDeck", #selector(quit), "q")
        menu.delegate = self
        item.menu = menu
    }

    private func add(_ menu: NSMenu, _ title: String, _ action: Selector, _ key: String) {
        let mi = NSMenuItem(title: title, action: action, keyEquivalent: key)
        mi.target = self
        menu.addItem(mi)
    }

    private func copy(_ s: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(s, forType: .string)
    }

    @objc private func copyDeck() { copy(links.deck) }
    @objc private func copySecure() { copy(links.secureDeck) }
    @objc private func copyProfile() { copy(links.profile) }
    @objc private func copyCamera() { copy(links.camera) }
    @objc private func openSettings() { NSWorkspace.shared.open(configDir) }
    @objc private func quit() { NSApp.terminate(nil) }

    @objc private func toggleLogin() {
        let svc = SMAppService.mainApp
        do {
            if svc.status == .enabled { try svc.unregister() } else { try svc.register() }
        } catch {
            alert("Could not change Open at Login", error.localizedDescription)
        }
    }
}

extension StatusMenu: NSMenuDelegate {
    func menuNeedsUpdate(_ menu: NSMenu) {
        // Only an .app bundle can be a login item; the plain terminal binary cannot.
        loginItem.isHidden = Bundle.main.bundleIdentifier == nil
        loginItem.state = SMAppService.mainApp.status == .enabled ? .on : .off
    }
}

func alert(_ title: String, _ text: String) {
    let a = NSAlert()
    a.messageText = title
    a.informativeText = text
    NSApp.activate(ignoringOtherApps: true)
    a.runModal()
}

/// Fatal error: printed for the terminal, shown as an alert for the menu bar app (which has no terminal).
func fail(_ msg: String) -> Never {
    print(msg)
    if Bundle.main.bundleIdentifier != nil { alert("OldPhoneDeck cannot start", msg) }
    exit(1)
}
