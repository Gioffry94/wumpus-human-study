"""Where finished games are kept: a branch of a GitHub repository, or a folder.

Only the standard library. Each game is one JSON file. On GitHub it is written
with the contents API, one commit per file, on a branch created the first time
from the repository's default branch.
"""

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request


class StorageError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class GitHubFolder:
    API = "https://api.github.com"

    def __init__(self, token, repo, branch, folder, timeout=20):
        if not token or not repo:
            raise StorageError("a GitHub token and a repository are needed")
        self.token, self.repo, self.branch = token, repo.strip("/ "), branch
        self.folder, self.timeout = folder.strip("/"), timeout
        self._branch_ready = False

    def _request(self, method, path, payload=None, missing_ok=False):
        body = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(f"{self.API}/repos/{self.repo}{path}", data=body, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("User-Agent", "wumpus-human-study")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = resp.read()
        except urllib.error.HTTPError as err:
            if missing_ok and err.code == 404:
                return None
            text = err.read().decode("utf-8", "replace")[:200]
            raise StorageError(f"GitHub answered {err.code} to {method} {path}: {text}", err.code) from None
        except urllib.error.URLError as err:
            raise StorageError(f"GitHub is not reachable: {err.reason}") from None
        return json.loads(data) if data else {}

    def _ensure_branch(self):
        if self._branch_ready:
            return
        if self._request("GET", f"/git/ref/heads/{self.branch}", missing_ok=True) is None:
            default = self._request("GET", "")["default_branch"]
            head = self._request("GET", f"/git/ref/heads/{default}")["object"]["sha"]
            try:
                self._request("POST", "/git/refs", {"ref": f"refs/heads/{self.branch}", "sha": head})
            except StorageError as err:
                if err.status != 422:          # 422: someone created it meanwhile
                    raise
        self._branch_ready = True

    def save(self, name, text, message):
        """Creates folder/name on the branch. Retries if the branch moved."""
        self._ensure_branch()
        path = urllib.parse.quote(f"{self.folder}/{name}")
        payload = {"message": message, "branch": self.branch,
                   "content": base64.b64encode(text.encode("utf-8")).decode("ascii")}
        for attempt in range(5):
            try:
                return self._request("PUT", f"/contents/{path}", payload)["commit"]["sha"]
            except StorageError as err:
                if err.status not in (409, 422) or attempt == 4:
                    raise
                time.sleep(1 + attempt)

    def names(self, sub):
        """File names already saved in folder/sub."""
        path = urllib.parse.quote(f"{self.folder}/{sub}")
        items = self._request("GET", f"/contents/{path}?ref={urllib.parse.quote(self.branch)}",
                              missing_ok=True) or []
        return [i["name"] for i in items if i.get("type") == "file"]

    def read(self, name):
        """Text of folder/name on the branch."""
        path = urllib.parse.quote(f"{self.folder}/{name}")
        item = self._request("GET", f"/contents/{path}?ref={urllib.parse.quote(self.branch)}")
        return base64.b64decode(item["content"]).decode("utf-8")


class LocalFolder:
    def __init__(self, folder):
        self.folder = folder

    def save(self, name, text, message):
        path = os.path.join(self.folder, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return "local"

    def names(self, sub):
        path = os.path.join(self.folder, sub)
        return sorted(os.listdir(path)) if os.path.isdir(path) else []

    def read(self, name):
        with open(os.path.join(self.folder, *name.split("/")), encoding="utf-8") as f:
            return f.read()
