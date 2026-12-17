"""Post only to the configured receiver. A redirect is not a delivery receipt."""

import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post(request, *, timeout):
    # A redirected GET could return a login page or fail to connect after the
    # receiver already got the POST. Neither outcome justifies resubmission.
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)
