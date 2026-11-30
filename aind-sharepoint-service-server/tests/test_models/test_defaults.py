"""Tests the defaults of the list models"""

import unittest
import warnings

from aind_sharepoint_service_server.models.las_2020 import Las2020List
from aind_sharepoint_service_server.models.nsb_2019 import NSB2019List
from aind_sharepoint_service_server.models.nsb_2023 import NSB2023List


class TestModelDefaults(unittest.TestCase):
    """Tests the default of every field matches the field's type"""

    def test_defaults_serialize_without_warnings(self):
        """Tests a model built from its defaults serializes without Pydantic
        serializer warnings, which a default that doesn't match its field's
        type (e.g., a string for an enum or bool field) causes"""
        for model in [Las2020List, NSB2019List, NSB2023List]:
            with self.subTest(model=model.__name__):
                with warnings.catch_warnings():
                    warnings.simplefilter("error")
                    model.model_validate({}).model_dump(mode="json")


if __name__ == "__main__":
    unittest.main()
