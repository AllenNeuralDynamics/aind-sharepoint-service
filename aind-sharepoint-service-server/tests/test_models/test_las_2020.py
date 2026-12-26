"""Tests methods in LAS 2020 models module"""

import json
import os
import unittest
from pathlib import Path

from pydantic import ValidationError

from aind_sharepoint_service_server.models.las_2020 import (
    Las2020List,
    LASTcprep,
    LASTctiss,
)

RESOURCES_DIR = (
    Path(os.path.dirname(os.path.realpath(__file__))) / ".." / "resources"
)


class TestLAS2020List(unittest.TestCase):
    """Tests methods in LAS2020List class"""

    @classmethod
    def setUpClass(cls):
        """Load json files before running tests."""
        with open(RESOURCES_DIR / "las_2020_second_response.json") as f:
            las_2020_list = json.load(f)

        cls.las_2020_list = las_2020_list["value"]

    def test_models_parsed(self):
        """Tests that item jsons can be parsed into models without errors."""
        models = [
            Las2020List.model_validate(list_item)
            for list_item in self.las_2020_list
        ]
        self.assertIsNotNone(models)

    def test_tissue_choices_ignore_case(self):
        """Tests TCTiss choices match regardless of letter case."""
        list_item = dict(self.las_2020_list[0])
        list_item["TCTiss"] = ["Right eye", "LEFT EYE", "Brain"]
        model = Las2020List.model_validate(list_item)
        self.assertEqual(
            [LASTctiss.RIGHT_EYE, LASTctiss.LEFT_EYE, LASTctiss.BRAIN],
            model.tc_tiss,
        )
        dumped = model.model_dump(mode="json", by_alias=True)
        self.assertEqual(["Right Eye", "Left Eye", "Brain"], dumped["TCTiss"])

    def test_unknown_tissue_choice_fails(self):
        """Tests TCTiss choices that don't match any case still fail."""
        list_item = dict(self.las_2020_list[0])
        list_item["TCTiss"] = ["Right eyes"]
        with self.assertRaises(ValidationError):
            Las2020List.model_validate(list_item)

    def test_whole_brain_perfusion_prep_parsed(self):
        """Tests the AF0144 TCPrep choice is accepted."""
        list_item = dict(self.las_2020_list[0])
        list_item["TCPrep"] = [
            "Mouse Whole Brain Perfusion and Processing "
            "for Viral Genetic Tools Pipeline (SOP AF0144)"
        ]
        model = Las2020List.model_validate(list_item)
        self.assertEqual(
            [LASTcprep.MOUSE_WHOLE_BRAIN_PERFUSION], model.tc_prep
        )


if __name__ == "__main__":
    unittest.main()
