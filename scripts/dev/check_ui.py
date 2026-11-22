import urllib.request
import re

html = urllib.request.urlopen("http://127.0.0.1:8790/").read().decode("utf-8")
js_match = re.search(r'src="/assets/([^"]+)"', html)
if js_match:
    js_url = f"http://127.0.0.1:8790/assets/{js_match.group(1)}"
    js = urllib.request.urlopen(js_url).read().decode("utf-8")
    print("Bundle length:", len(js))
    print("Has tool_approval:", "tool_approval" in js)
    print("Has approval buttons/text:", [w for w in ["Approve", "Deny", "Reject", "paused"] if w in js])
    # Find UI routes
    routes = set(re.findall(r'path:"([^"]+)"', js))
    print("UI Routes:", sorted(list(routes)))

