import xml.etree.ElementTree as ET
from config.result import Result

def generate_junit_report(results, output_path="test_report.xml"):
    testsuites = ET.Element("testsuites")
    ts = ET.SubElement(testsuites, "testsuite", name="KunLun Offline Demo", tests=str(len(results)))
    for cid, mod, status, msg, dur in results:
        tc = ET.SubElement(ts, "testcase", classname="auto_test", name=f"[{cid}] {mod}", time=f"{dur:.3f}")
        if status == Result.FAIL:
            ET.SubElement(tc, "failure", message=msg).text = msg
        elif status == Result.ERROR:
            ET.SubElement(tc, "error", message=msg).text = msg
        elif status == Result.SKIP:
            ET.SubElement(tc, "skipped", message="disabled")
    tree = ET.ElementTree(testsuites)
    with open(output_path, 'wb') as f:
        tree.write(f, encoding="utf-8", xml_declaration=True)