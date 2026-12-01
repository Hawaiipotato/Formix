import AppKit
import ApplicationServices

func attribute(_ item: AXUIElement, _ key: CFString) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(item, key, &value) == .success ? value : nil
}

guard AXIsProcessTrusted() else {
    print("observer unavailable: Accessibility permission is not granted")
    exit(2)
}
let agents = ["UserNotificationCenter", "CoreServicesUIAgent", "SecurityAgent"]
for app in NSWorkspace.shared.runningApplications where agents.contains(app.executableURL?.lastPathComponent ?? "") {
    let process = AXUIElementCreateApplication(app.processIdentifier)
    let windows = attribute(process, kAXWindowsAttribute as CFString) as? [AXUIElement] ?? []
    for window in windows {
        var elements = [window]
        var text = ""
        var deny: AXUIElement?
        while let item = elements.popLast() {
            let title = attribute(item, kAXTitleAttribute as CFString) as? String ?? ""
            text += " " + title + " " + (attribute(item, kAXValueAttribute as CFString) as? String ?? "")
            if ["Don’t Allow", "Don't Allow", "不允许"].contains(title) { deny = item }
            elements += attribute(item, kAXChildrenAttribute as CFString) as? [AXUIElement] ?? []
        }
        if let button = deny, ["Formix", "格式转换通", "Python"].contains(where: { text.contains($0) }),
           ["Documents", "文稿"].contains(where: { text.contains($0) }) {
            guard AXUIElementPerformAction(button, kAXPressAction as CFString) == .success else { exit(3) }
            print("observed and denied: " + text)
            exit(0)
        }
    }
}
print("not observed")
