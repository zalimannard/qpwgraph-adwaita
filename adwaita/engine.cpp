// SPDX-License-Identifier: GPL-2.0-or-later
#include "config.h"
#include "qpwgraph_alsamidi.h"
#include "qpwgraph_canvas.h"
#include "qpwgraph_connect.h"
#include "qpwgraph_patchbay.h"
#include "qpwgraph_pipewire.h"
#include <QApplication>
#include <QDomDocument>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSaveFile>
#include <QSocketNotifier>
#include <QTemporaryDir>
#include <QTimer>
#include <cstdio>
#include <unistd.h>

static void sendMessage(const QJsonObject &message) {
  auto data = QJsonDocument(message).toJson(QJsonDocument::Compact);
  std::fwrite(data.constData(), 1, data.size(), stdout);
  std::fputc('\n', stdout);
  std::fflush(stdout);
}

static QString nodeKey(qpwgraph_node *n) {
  return QString("%1/%2/%3")
      .arg(n->nodeType())
      .arg(n->nodeId())
      .arg(n->nodeMode());
}

static QString portKey(qpwgraph_port *p) {
  return nodeKey(p->portNode()) +
         QString("/%1/%2/").arg(p->portId()).arg(p->portMode()) +
         p->portNode()->nodeNameEx() + "/" + p->portName();
}

class Engine : public QObject {
  qpwgraph_canvas canvas;
  qpwgraph_pipewire wire{&canvas};
#ifdef CONFIG_ALSA_MIDI
  qpwgraph_alsamidi alsa{&canvas};
#endif
  QTimer timer;
  QString profile;

  void route(qpwgraph_port *out, qpwgraph_port *in, bool on) {
    if (qpwgraph_pipewire::isNodeType(out->portNode()->nodeType()))
      wire.connectPorts(out, in, on);
#ifdef CONFIG_ALSA_MIDI
    else
      alsa.connectPorts(out, in, on);
#endif
    timer.start();
  }

  void refresh() {
    wire.updateItems();
#ifdef CONFIG_ALSA_MIDI
    alsa.updateItems();
#endif
    QJsonArray nodes, links;
    for (auto *item : canvas.scene()->items()) {
      if (auto *n = qgraphicsitem_cast<qpwgraph_node *>(item)) {
        QJsonArray sockets;
        for (auto *p : n->ports()) {
          auto key = portKey(p);
          auto type = qpwgraph_patchbay::textFromPortType(p->portType());
          sockets.append(QJsonObject{{"key", key},
                                     {"name", p->portNameLabel()},
                                     {"out", p->isOutput()},
                                     {"type", type ? type : "other"}});
        }
        nodes.append(QJsonObject{{"key", nodeKey(n)},
                                 {"name", n->nodeNameEx()},
                                 {"mode", int(n->nodeMode())},
                                 {"ports", sockets}});
      } else if (auto *l = qgraphicsitem_cast<qpwgraph_connect *>(item)) {
        auto *a = l->port1(), *b = l->port2();
        if (a && b)
          links.append(a->isOutput() ? QJsonArray{portKey(a), portKey(b)}
                                     : QJsonArray{portKey(b), portKey(a)});
      }
    }
    auto *bay = canvas.patchbay();
    QJsonArray rules;
    for (auto *r : bay->items()) {
      rules.append(QJsonArray{r->node1, r->port1, r->node2, r->port2});
    }
    sendMessage({{"nodes", nodes},
                 {"links", links},
                 {"profile", QFileInfo(profile).fileName()},
                 {"profilePath", profile},
                 {"active", bay->isActivated()},
                 {"exclusive", bay->isExclusive()},
                 {"rules", rules}});
    if (bay->isActivated())
      bay->scan();
  }

public:
  Engine() {
    canvas.setPatchbayAutoPin(false);
    timer.setSingleShot(true);
    timer.setInterval(75);
    connect(&timer, &QTimer::timeout, this, &Engine::refresh);
    // Coalesce bursts without postponing refresh indefinitely on a busy graph.
    auto schedule = [this] {
      if (!timer.isActive())
        timer.start();
    };
    connect(&wire, &qpwgraph_pipewire::changed, this, schedule,
            Qt::QueuedConnection);
#ifdef CONFIG_ALSA_MIDI
    connect(&alsa, &qpwgraph_alsamidi::changed, this, schedule,
            Qt::QueuedConnection);
#endif
    connect(&canvas,
            qOverload<qpwgraph_port *, qpwgraph_port *>(
                &qpwgraph_canvas::connected),
            this, [this](auto *a, auto *b) { route(a, b, true); });
    connect(&canvas, &qpwgraph_canvas::disconnected, this,
            [this](auto *a, auto *b) { route(a, b, false); });
    timer.start();
  }

  void handle(const QJsonObject &msg) {
    auto op = msg["op"].toString();
    auto path = msg["path"].toString();
    auto *bay = canvas.patchbay();
    if (op == "link" || op == "unlink") {
      const auto outKey = msg["out"].toString();
      const auto inKey = msg["in"].toString();
      qpwgraph_port *a = nullptr, *b = nullptr;
      for (auto *item : canvas.scene()->items()) {
        auto *port = qgraphicsitem_cast<qpwgraph_port *>(item);
        if (!port)
          continue;
        const auto key = portKey(port);
        if (key == outKey)
          a = port;
        if (key == inKey)
          b = port;
        if (a && b)
          break;
      }
      if (!a || !b || !a->isOutput() || !b->isInput() ||
          a->portType() != b->portType() ||
          a->portNode()->nodeType() != b->portNode()->nodeType()) {
        sendMessage({{"error", "Порты изменились или несовместимы."}});
        return;
      }
      route(a, b, op == "link");
    } else if (op == "save") {
      QTemporaryDir tmp;
      QString snapshot = tmp.filePath(QFileInfo(path).fileName());
      qpwgraph_patchbay current(&canvas);
      current.snap();
      QFile input(snapshot);
      QSaveFile output(path);
      if (!tmp.isValid() || !current.save(snapshot) ||
          !input.open(QIODevice::ReadOnly) ||
          !output.open(QIODevice::WriteOnly) ||
          output.write(input.readAll()) != input.size() || !output.commit())
        sendMessage({{"error", "Не удалось сохранить схему."}});
      else
        sendMessage({{"notice", "Снимок соединений сохранён."}});
    } else if (op == "load") {
      qpwgraph_patchbay check(&canvas);
      QFile source(path);
      QDomDocument doc;
      if (!source.open(QIODevice::ReadOnly) || !doc.setContent(&source) ||
          doc.documentElement().tagName() != "patchbay" ||
          doc.documentElement().firstChildElement("items").isNull() ||
          !check.load(path)) {
        sendMessage({{"error", "Не удалось открыть схему."}});
        return;
      }
      bay->setActivated(false);
      bay->setExclusive(false);
      bay->clear();
      bay->setItems(check.items());
      profile = QFileInfo(path).absoluteFilePath();
      refresh();
    } else if (op == "exclusive" && !profile.isEmpty()) {
      bay->setExclusive(msg["value"].toBool());
      refresh();
    } else if (op == "active" && !profile.isEmpty()) {
      bay->setActivated(msg["value"].toBool());
      refresh();
    }
  }
};

int main(int argc, char **argv) {
  qputenv("QT_QPA_PLATFORM", "offscreen");
  QApplication app(argc, argv);
  Engine engine;
  QSocketNotifier input(STDIN_FILENO, QSocketNotifier::Read);
  QByteArray buffer;
  QObject::connect(&input, &QSocketNotifier::activated, &app, [&] {
    char chunk[4096];
    auto size = ::read(STDIN_FILENO, chunk, sizeof chunk);
    if (size <= 0) {
      app.quit();
      return;
    }
    buffer.append(chunk, size);
    qsizetype pos;
    while ((pos = buffer.indexOf('\n')) >= 0) {
      engine.handle(QJsonDocument::fromJson(buffer.left(pos)).object());
      buffer.remove(0, pos + 1);
    }
  });
  return app.exec();
}
