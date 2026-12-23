import AppKit
let args = CommandLine.arguments
guard args.count == 3, let pid = Int32(args[1]), pid > 0 else { exit(64) }
let file = URL(fileURLWithPath: args[2])
let event = NSAppleEventDescriptor(eventClass: AEEventClass(kCoreEventClass),
    eventID: AEEventID(kAEOpenDocuments), targetDescriptor: NSAppleEventDescriptor(processIdentifier: pid),
    returnID: AEReturnID(kAutoGenerateReturnID), transactionID: AETransactionID(kAnyTransactionID))
let docs = NSAppleEventDescriptor.list()
docs.insert(NSAppleEventDescriptor(fileURL: file), at: 1)
event.setParam(docs, forKeyword: AEKeyword(keyDirectObject))
for attempt in 0..<24 {
    do {
        try event.sendEvent(options: [.noReply, .neverInteract], timeout: 5)
        exit(0)
    } catch let error as NSError {
        if error.code != -600 || attempt == 23 {
            fputs("Target could not open fixture (OSStatus \(error.code))\n",stderr)
            exit(1)
        }
        Thread.sleep(forTimeInterval: 0.4)
    }
}
