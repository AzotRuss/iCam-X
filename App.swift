import UIKit
import ARKit
import PhotosUI
import Network

@main
class AppDelegate: UIResponder, UIApplicationDelegate {
    var window: UIWindow?
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        window = UIWindow()
        window?.rootViewController = CameraController()
        window?.makeKeyAndVisible()
        return true
    }
}

final class CameraController: UIViewController, ARSCNViewDelegate, PHPickerViewControllerDelegate {
    private let sceneView = ARSCNView()
    private let slider = UISlider()
    private let plane = SCNPlane(width: 0.2, height: 0.2)
    private lazy var maskNode = SCNNode(geometry: plane)
    private var masks: [URL] = []
    private var current = 0
    private let folder = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]

    private var listener: NWListener?
    private var clients: [NWConnection] = []
    private var busy = Set<ObjectIdentifier>()
    private let address = UILabel()

    override func viewDidLoad() {
        super.viewDidLoad()
        sceneView.frame = view.bounds
        sceneView.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        sceneView.delegate = self
        view.addSubview(sceneView)

        maskNode.position = SCNVector3(0, 0, 0.06)
        maskNode.renderingOrder = 1
        plane.firstMaterial?.lightingModel = .constant
        plane.firstMaterial?.isDoubleSided = true
        plane.firstMaterial?.readsFromDepthBuffer = false

        slider.minimumValue = 0.5
        slider.maximumValue = 2.5
        slider.value = 1
        slider.addTarget(self, action: #selector(resize), for: .valueChanged)

        let row = UIStackView(arrangedSubviews: [
            button("Добавить", #selector(addMask)),
            button("Следующая", #selector(nextMask)),
            button("Фото", #selector(takePhoto))
        ])
        row.distribution = .fillEqually
        row.spacing = 8
        let stack = UIStackView(arrangedSubviews: [slider, row])
        stack.axis = .vertical
        stack.spacing = 12
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 16),
            stack.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -16),
            stack.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor, constant: -12)
        ])
        address.textColor = .white
        address.textAlignment = .center
        address.text = "IP для компьютера: \(wifiAddress() ?? "включите Wi-Fi")"
        stack.insertArrangedSubview(address, at: 0)
        reload()
        show()
        startServer()
    }

    private func startServer() {
        UIApplication.shared.isIdleTimerDisabled = true
        listener = try? NWListener(using: .tcp, on: 8080)
        listener?.newConnectionHandler = { [weak self] connection in
            connection.start(queue: .main)
            connection.receive(minimumIncompleteLength: 1, maximumLength: 4096) { _, _, _, _ in
                let header = "HTTP/1.0 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=frame\r\n\r\n"
                connection.send(content: Data(header.utf8), completion: .contentProcessed { _ in })
                self?.clients.append(connection)
            }
        }
        listener?.start(queue: .main)
        Timer.scheduledTimer(withTimeInterval: 1.0 / 20, repeats: true) { [weak self] _ in self?.sendFrame() }
    }

    private func sendFrame() {
        clients.removeAll {
            if case .failed = $0.state { return true }
            if case .cancelled = $0.state { return true }
            return false
        }
        if clients.isEmpty { return }
        let shot = sceneView.snapshot()
        let size = CGSize(width: 640, height: 480)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let jpeg = UIGraphicsImageRenderer(size: size, format: format).jpegData(withCompressionQuality: 0.7) { context in
            // Обрезаем до 4:3 и отменяем зеркало фронтальной камеры
            context.cgContext.translateBy(x: size.width, y: 0)
            context.cgContext.scaleBy(x: -1, y: 1)
            let height = size.width * shot.size.height / shot.size.width
            shot.draw(in: CGRect(x: 0, y: (size.height - height) / 2, width: size.width, height: height))
        }
        var part = Data("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: \(jpeg.count)\r\n\r\n".utf8)
        part.append(jpeg)
        part.append(Data("\r\n".utf8))
        for client in clients {
            let id = ObjectIdentifier(client)
            if busy.contains(id) { continue }
            busy.insert(id)
            client.send(content: part, completion: .contentProcessed { [weak self] error in
                self?.busy.remove(id)
                if error != nil { client.cancel() }
            })
        }
    }

    private func wifiAddress() -> String? {
        var list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0 else { return nil }
        defer { freeifaddrs(list) }
        var next = list
        while let item = next?.pointee {
            next = item.ifa_next
            guard let addr = item.ifa_addr, addr.pointee.sa_family == UInt8(AF_INET),
                  String(cString: item.ifa_name) == "en0" else { continue }
            var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            getnameinfo(addr, socklen_t(addr.pointee.sa_len), &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST)
            return String(cString: host)
        }
        return nil
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        guard ARFaceTrackingConfiguration.isSupported else { return }
        sceneView.session.run(ARFaceTrackingConfiguration())
    }

    private func button(_ title: String, _ action: Selector) -> UIButton {
        var config = UIButton.Configuration.filled()
        config.title = title
        let b = UIButton(configuration: config)
        b.addTarget(self, action: action, for: .touchUpInside)
        return b
    }

    private func reload() {
        let files = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
        masks = files.filter { $0.pathExtension == "png" }.sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    private func show() {
        guard current < masks.count, let image = UIImage(contentsOfFile: masks[current].path) else {
            maskNode.isHidden = true
            return
        }
        plane.height = 0.2 * image.size.height / image.size.width
        plane.firstMaterial?.diffuse.contents = image
        maskNode.isHidden = false
    }

    @objc private func resize() {
        maskNode.scale = SCNVector3(slider.value, slider.value, 1)
    }

    // Последнее положение в списке: без маски
    @objc private func nextMask() {
        current = (current + 1) % (masks.count + 1)
        show()
    }

    // Выбор картинки из «Фото»
    @objc private func addMask() {
        var config = PHPickerConfiguration()
        config.filter = .images
        let picker = PHPickerViewController(configuration: config)
        picker.delegate = self
        present(picker, animated: true)
    }

    func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
        picker.dismiss(animated: true)
        guard let provider = results.first?.itemProvider, provider.canLoadObject(ofClass: UIImage.self) else { return }
        provider.loadObject(ofClass: UIImage.self) { object, _ in
            guard let data = (object as? UIImage)?.pngData() else { return }
            DispatchQueue.main.async {
                let name = "\(Int(Date().timeIntervalSince1970)).png"
                try? data.write(to: self.folder.appendingPathComponent(name))
                self.reload()
                self.current = max(self.masks.count - 1, 0)
                self.show()
            }
        }
    }

    @objc private func takePhoto() {
        UIImageWriteToSavedPhotosAlbum(sceneView.snapshot(), nil, nil, nil)
        view.alpha = 0.3
        UIView.animate(withDuration: 0.3) { self.view.alpha = 1 }
    }

    func renderer(_ renderer: SCNSceneRenderer, nodeFor anchor: ARAnchor) -> SCNNode? {
        guard anchor is ARFaceAnchor else { return nil }
        let node = SCNNode()
        node.addChildNode(maskNode)
        return node
    }
}
