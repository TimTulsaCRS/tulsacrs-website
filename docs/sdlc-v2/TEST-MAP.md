# SDLC v2 Test Map

- O1: `tests/test_helloworld_publisher.py::test_O1_helloworld_route_shows_visible_heading`
  serves this checkout over loopback HTTP, opens `/helloworld` in headless Chrome, and asserts the final same-origin route is HTTP 200 at `/helloworld/` with a visible `Hello World` heading.
- O2: `tests/test_helloworld_publisher.py::test_O2_publish_writes_only_helloworld_and_refuses_foreign_target`
  runs the real publisher with fake FTPS and fake public HTTPS checks, covering fresh release, retry, receipt safety, target refusal states, exact-byte verification, public heading validation, secret hygiene, and invalid source handling.
- O3: `tests/test_helloworld_publisher.py::test_O3_undo_removes_only_release_owned_page_and_is_retry_safe`
  runs the same command in undo mode with the fake FTPS and public checks, covering no-receipt refusal, owned-page deletion, partial undo resume, receipt removal, fresh public 404 checks, and refusal of unsafe live states.
