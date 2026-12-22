import socket
import unittest
from io import BytesIO
from unittest.mock import Mock, patch

from printlogger import windows


class PrinterConnection(unittest.TestCase):
    def setUp(self):
        self.spool = self.enterContext(patch.object(windows, "win32print"))
        self.spool.PRINTER_STATUS_PAUSED = 1
        self.spool.GetPrinter.return_value = {"pPortName": "OfficePort"}
        self.registry = self.enterContext(patch.object(windows, "winreg"))
        self.values = {"Protocol": 1, "HostName": "192.0.2.14", "PortNumber": 9100}
        self.registry.QueryValueEx.side_effect = self.read_value
        self.connect = self.enterContext(patch.object(windows.socket, "create_connection"))

    def read_value(self, key, field):
        if field not in self.values:
            raise FileNotFoundError(field)
        return self.values[field], 0

    def sharp_job(self, copies=1, status=0):
        driver = "SHARP MX-M356NV PCL6"
        self.spool.GetPrinter.return_value.update(pDriverName=driver, Status=status)
        path = Mock()
        path.open.return_value = BytesIO(b"rendered")
        return dict(printer="Office", driver=driver, transportCopies=copies), path, "job"

    def test_sharp_socket_receives_exact_driver_stream_and_eof(self):
        with socket.socket() as listener, socket.socket() as client:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(3)
            client.connect(listener.getsockname())
            self.connect.return_value = client
            windows.send_raw(*self.sharp_job())
            with listener.accept()[0] as peer:
                peer.settimeout(3)
                with peer.makefile("rb") as stream:
                    self.assertEqual(stream.read(), b"rendered")
        self.connect.assert_called_once_with(("192.0.2.14", 9100), timeout=5)
        self.spool.StartDocPrinter.assert_not_called()

    def test_raw_socket_failure_never_falls_back_or_replays(self):
        stream = self.connect.return_value.__enter__.return_value
        stream.sendall.side_effect = ConnectionResetError()
        with self.assertRaisesRegex(windows.PrinterHandoffError, "transfer 1/2 interrupted"):
            windows.send_raw(*self.sharp_job(2))
        self.connect.assert_called_once()
        stream.sendall.assert_called_once()
        self.spool.StartDocPrinter.assert_not_called()

    def test_sharp_respects_paused_queue_and_non_raw_ports(self):
        with self.assertRaisesRegex(windows.PrinterHandoffError, "paused"):
            windows.send_raw(*self.sharp_job(status=1))
        self.spool.StartDocPrinter.assert_not_called()
        self.spool.WritePrinter.return_value = 8
        with patch.object(windows, "start_rendered_job", return_value=3) as start:
            self.values["Protocol"] = 2
            windows.send_raw(*self.sharp_job())
            self.values.update(Protocol=1, PortNumber=9101)
            windows.send_raw(*self.sharp_job())
            self.assertEqual(start.call_count, 2)
        self.connect.assert_not_called()

    def test_reads_live_port_and_closes_without_sending_bytes(self):
        self.assertTrue(windows.printer_ready("Sharp"))
        self.spool.OpenPrinter.assert_called_once_with("Sharp")
        self.assertTrue(self.registry.OpenKey.call_args.args[1].endswith(r"\Ports\OfficePort"))
        self.connect.assert_called_once_with(("192.0.2.14", 9100), timeout=2)
        self.connect.return_value.__exit__.assert_called_once()
        self.connect.return_value.__enter__.return_value.sendall.assert_not_called()
        self.values = {"Protocol": 2, "IPAddress": "192.0.2.17", "PortNumber": 515}
        self.connect.side_effect = TimeoutError()
        self.assertFalse(windows.printer_ready("Epson"))
        self.connect.assert_called_with(("192.0.2.17", 515), timeout=2)

    def test_windows_handles_unknown_ports_hostnames_and_loopback(self):
        for host in ("127.0.0.1", "::1", "printer.local", ""):
            self.values["HostName"] = host
            self.assertTrue(windows.printer_ready("Office"))
        self.registry.OpenKey.side_effect = FileNotFoundError()
        self.assertTrue(windows.printer_ready("USB Epson"))
        self.connect.assert_not_called()

    def test_sharp_snapshot_only_reports_job_metadata_and_never_changes_the_queue(self):
        jid = "11111111-2222-3333-4444-555555555555"
        self.spool.GetPrinter.side_effect = lambda h, level: {"pDriverName": h + " PCL6"}
        self.spool.OpenPrinter.side_effect = lambda name: name
        self.spool.EnumJobs.return_value = [
            dict(JobId=3, pDocument="Print Logger " + jid, Status=2, Submitted="yesterday"),
            dict(JobId=4, pDocument="private.pdf", pUserName="employee", Status=1),
        ]
        routes = {"a": {"printer": "SHARP"}, "b": {"printer": "Epson"}}
        with self.assertLogs(level="INFO") as logs:
            windows.log_sharp_queues(routes)
        self.spool.EnumJobs.assert_called_once_with("SHARP", 0, 4096, 1)
        self.assertEqual({c[0] for c in self.spool.method_calls},
                         {"OpenPrinter", "ClosePrinter", "GetPrinter", "EnumJobs"})
        messages = " ".join(logs.output)
        self.assertIn(jid, messages)
        self.assertIn("untagged", messages)
        self.assertNotIn("private", messages)
        self.assertNotIn("employee", messages)

    def test_sharp_handoff_links_windows_job_to_logger_id(self):
        path = Mock()
        path.open.return_value = BytesIO(b"rendered")
        self.spool.WritePrinter.return_value = 8
        with patch.object(windows, "start_rendered_job", return_value=42) as start, self.assertLogs(level="INFO") as logs:
            windows.send_raw(dict(printer="Office", driver="Sharp PCL6"), path, "test-id")
        start.assert_called_once()
        self.spool.EndDocPrinter.assert_called_once()
        self.assertIn("Windows job 42 accepted PrintLogger=test-id", " ".join(logs.output))
