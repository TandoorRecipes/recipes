import gzip
import traceback
import uuid
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from bs4 import Tag
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist
from django.core.files import File
from django.db import IntegrityError
from django.http import HttpResponse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django_scopes import scope
from lxml import etree

from cookbook.helper.image_processing import handle_image
from cookbook.models import Keyword, Recipe
from recipes.settings import DEBUG, EXPORT_FILE_CACHE_DURATION, MAX_ZIP_FILE_COUNT, MAX_ZIP_FILE_SIZE, MAX_ZIP_NESTING_DEPTH, MAX_ZIP_TOTAL_SIZE


class Integration:
    request = None
    keyword = None
    files = None
    export_type = None
    ignored_recipes = []
    import_log = None
    import_duplicates = False

    import_meal_plans = True
    import_shopping_lists = True
    nutrition_per_serving = False

    def __init__(self, request, export_type):
        """
        Integration for importing and exporting recipes
        :param request: request context of import session (used to link user to created objects)
        """
        self.request = request
        self.export_type = export_type
        self.ignored_recipes = []

        description = f'Imported by {request.user.get_user_display_name()} at {date_format(timezone.now(), "DATETIME_FORMAT")}. Type: {export_type}'

        try:
            last_kw = Keyword.objects.filter(name__regex=r'^(Import [0-9]+)', space=request.space).latest('created_at')
            name = f'Import {int(last_kw.name.replace("Import ", "")) + 1}'
        except (ObjectDoesNotExist, ValueError):
            name = 'Import 1'

        parent, created = Keyword.objects.get_or_create(name='Import', space=request.space)
        try:
            self.keyword = parent.add_child(name=name, description=description, space=request.space)
        except (IntegrityError, ValueError):  # in case, for whatever reason, the name does exist append UUID to it. Not nice but works for now.
            self.keyword = parent.add_child(name=f'{name} {str(uuid.uuid4())[0:8]}', description=description, space=request.space)

    def get_zip_file(self, file):
        """
        Safely open a zip file and check the total decompressed size and file count
        :param file: in memory file
        :return: ZipFile object
        """
        zip_file = ZipFile(file)
        if len(zip_file.infolist()) > MAX_ZIP_FILE_COUNT:
            raise Exception(_('Too many files in zip') + ' ' + str(len(zip_file.infolist())) + '/' + str(MAX_ZIP_FILE_COUNT))

        total_size = sum([z.file_size for z in zip_file.infolist()])
        if total_size > MAX_ZIP_TOTAL_SIZE:
            raise Exception(_('Zip file too large') + ' ' + str(total_size) + '/' + str(MAX_ZIP_TOTAL_SIZE))
        return zip_file

    def safe_read(self, zip_file, filename, depth=0):
        """
        Safely read a file from a zip file and check the decompressed size.
        If the file is a zip file, it also checks for nesting depth.
        :param zip_file: ZipFile object
        :param filename: filename or ZipInfo object
        :param depth: current nesting depth
        :return: bytes
        """
        if depth > MAX_ZIP_NESTING_DEPTH:
            raise Exception(_('Nested zip files too deep') + ' ' + str(depth) + '/' + str(MAX_ZIP_NESTING_DEPTH))

        if isinstance(filename, str):
            info = zip_file.getinfo(filename)
        else:
            info = filename

        if info.file_size > MAX_ZIP_FILE_SIZE:
            raise Exception(_('File in zip too large') + ' ' + str(info.file_size) + '/' + str(MAX_ZIP_FILE_SIZE) )

        return zip_file.read(info)

    def safe_gzip_read(self, file, max_size=MAX_ZIP_FILE_SIZE):
        """
        Safely decompress a gzip file and check the decompressed size.
        :param file: in memory file, file-like object, or bytes
        :param max_size: maximum decompressed size allowed
        :return: bytes
        """
        if isinstance(file, bytes):
            file = BytesIO(file)

        with gzip.open(file, 'rb') as gz:
            data = gz.read(max_size + 1)
            if len(data) > max_size:
                raise Exception(_('Decompressed file exceeds maximum allowed file size.') + f' > {max_size}')
            return data

    def do_export(self, recipes, el):

        with scope(space=self.request.space):
            el.total_recipes = len(recipes)
            el.cache_duration = EXPORT_FILE_CACHE_DURATION
            el.save()

            files = self.get_files_from_recipes(recipes, el, self.request.COOKIES)

            if len(files) == 1:
                filename, file = files[0]
                export_filename = filename
                export_file = file

            else:
                # zip the files if there is more then one file
                export_filename = self.get_export_file_name()
                export_stream = BytesIO()
                export_obj = ZipFile(export_stream, 'w')

                for filename, file in files:
                    export_obj.writestr(filename, file)

                export_obj.close()
                export_file = export_stream.getvalue()

            cache.set('export_file_' + str(el.pk), {'filename': export_filename, 'file': export_file}, EXPORT_FILE_CACHE_DURATION)
            el.running = False
            el.save()

        response = HttpResponse(export_file, content_type='application/force-download')
        response['Content-Disposition'] = 'attachment; filename="' + export_filename + '"'
        return response

    def import_file_name_filter(self, zip_info_object):
        """
        Since zipfile.namelist() returns all files in all subdirectories this function allows filtering of files
        If false is returned the file will be ignored
        By default all files are included
        :param zip_info_object: ZipInfo object
        :return: Boolean if object should be included
        """
        return True

    def do_import(self, files, il, import_duplicates, meal_plans=True, shopping_lists=True, nutrition_per_serving=False):
        """
        Imports given files
        :param import_duplicates: if true duplicates are imported as well
        :param files: List of in memory files
        :param il: Import Log object to refresh while running
        :return: HttpResponseRedirect to the recipe search showing all imported recipes
        """
        with scope(space=self.request.space):
            self.import_log = il
            self.import_duplicates = import_duplicates

            self.import_meal_plans = meal_plans
            self.import_shopping_lists = shopping_lists
            self.nutrition_per_serving = nutrition_per_serving

            try:
                self.files = files
                for f in files:
                    if 'RecipeKeeper' in f['name']:
                        import_zip = self.get_zip_file(f['file'])
                        file_list = []
                        for z in import_zip.filelist:
                            if self.import_file_name_filter(z):
                                file_list.append(z)
                        il.total_recipes += len(file_list)

                        for z in file_list:
                            data_list = self.split_recipe_file(self.safe_read(import_zip, z.filename).decode('utf-8'))
                            for d in data_list:
                                recipe = self.get_recipe_from_file(d)
                                recipe.keywords.add(self.keyword)
                                il.msg += self.get_recipe_processed_msg(recipe)
                                self.handle_duplicates(recipe, import_duplicates)
                                il.imported_recipes += 1
                                il.save()
                        import_zip.close()
                    elif '.zip' in f['name'] or '.paprikarecipes' in f['name'] or '.mcb' in f['name']:
                        import_zip = self.get_zip_file(f['file'])
                        file_list = []
                        for z in import_zip.filelist:
                            if self.import_file_name_filter(z):
                                file_list.append(z)
                        il.total_recipes += len(file_list)

                        import cookbook
                        if isinstance(self, cookbook.integration.copymethat.CopyMeThat):
                            file_list = self.split_recipe_file(BytesIO(self.safe_read(import_zip, 'recipes.html')))
                            il.total_recipes += len(file_list)

                        if isinstance(self, cookbook.integration.cookmate.Cookmate):
                            # Safe upper bounds to preserve server stability and prevent memory exhaustion
                            MAX_IMPORT_RECIPES = 1000
                            MAX_TOTAL_XML_BYTES = 50 * 1024 * 1024  # 50 MB uncompressed XML limit

                            new_file_list = []
                            total_bytes_read = 0
                            budget_exceeded = False

                            for file in file_list:
                                # Check cumulative raw byte budget before reading/parsing
                                file_bytes = self.safe_read(import_zip, file.filename)
                                total_bytes_read += len(file_bytes)

                                if total_bytes_read > MAX_TOTAL_XML_BYTES:
                                    il.msg += f'WARNING: Cumulative file size exceeded {MAX_TOTAL_XML_BYTES // (1024 * 1024)} MB limit. Remaining files skipped.\n'
                                    break

                                parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
                                file_root = etree.parse(BytesIO(file_bytes), parser=parser).getroot()

                                for child in file_root.iterchildren():
                                    if len(new_file_list) >= MAX_IMPORT_RECIPES:
                                        il.msg += f'WARNING: Recipe import limit reached ({MAX_IMPORT_RECIPES} recipes). Additional recipes in file skipped.\n'
                                        budget_exceeded = True
                                        break

                                    new_file_list.append(child)

                                if budget_exceeded:
                                    break
                            il.total_recipes = len(new_file_list)
                            file_list = new_file_list

                        if isinstance(self, cookbook.integration.gourmet.Gourmet):
                            self.import_zip = import_zip
                            new_file_list = []
                            for file in file_list:
                                if file.file_size == 0:
                                    next
                                if file.filename.startswith("index.htm"):
                                    next
                                if file.filename.endswith(".htm"):
                                    new_file_list += self.split_recipe_file(BytesIO(self.safe_read(import_zip, file.filename)))
                            il.total_recipes = len(new_file_list)
                            file_list = new_file_list

                        if isinstance(self, cookbook.integration.mealie1.Mealie1):
                            # since the mealie 1.0 export is a backup and not a classic recipe export we treat it a bit differently
                            self.get_recipe_from_file(import_zip)
                        else:
                            for z in file_list:
                                try:
                                    if not hasattr(z, 'filename') or isinstance(z, Tag):
                                        recipe = self.get_recipe_from_file(z)
                                    else:
                                        recipe = self.get_recipe_from_file(BytesIO(self.safe_read(import_zip, z.filename)))
                                    recipe.keywords.add(self.keyword)
                                    il.msg += self.get_recipe_processed_msg(recipe)
                                    self.handle_duplicates(recipe, import_duplicates)
                                    il.imported_recipes += 1
                                    il.save()
                                except Exception as e:
                                    traceback.print_exc()
                                    fn = "" if not hasattr(z, 'filename') else f'IMPORTING {z.filename}'
                                    self.handle_exception(e, log=il, message=f'-------------------- \nERROR {fn}\n{e}\n--------------------\n')
                        import_zip.close()
                    elif '.json' in f['name'] or '.xml' in f['name'] or '.txt' in f['name'] or '.mmf' in f['name'] or '.rk' in f['name'] or '.melarecipe' in f['name'] or '.pestle' in f['name']:
                        data_list = self.split_recipe_file(f['file'])
                        il.total_recipes += len(data_list)
                        for d in data_list:
                            try:
                                recipe = self.get_recipe_from_file(d)
                                recipe.keywords.add(self.keyword)
                                il.msg += self.get_recipe_processed_msg(recipe)
                                self.handle_duplicates(recipe, import_duplicates)
                                il.imported_recipes += 1
                                il.save()
                            except Exception as e:
                                self.handle_exception(e, log=il, message=f'-------------------- \nERROR \n{e}\n--------------------\n')
                    elif '.rtk' in f['name']:
                        import_zip = self.get_zip_file(f['file'])
                        for z in import_zip.filelist:
                            if self.import_file_name_filter(z):
                                data_list = self.split_recipe_file(self.safe_read(import_zip, z.filename).decode('utf-8'))
                                il.total_recipes += len(data_list)

                                for d in data_list:
                                    try:
                                        recipe = self.get_recipe_from_file(d)
                                        recipe.keywords.add(self.keyword)
                                        il.msg += self.get_recipe_processed_msg(recipe)
                                        self.handle_duplicates(recipe, import_duplicates)
                                        il.imported_recipes += 1
                                        il.save()
                                    except Exception as e:
                                        self.handle_exception(e, log=il, message=f'-------------------- \nERROR \n{e}\n--------------------\n')
                        import_zip.close()
                    else:

                        buffer = f['file']
                        buffer.name = f['name']  # preserve file name in case integrations use them for naming
                        recipe = self.get_recipe_from_file(buffer)
                        recipe.keywords.add(self.keyword)
                        il.msg += self.get_recipe_processed_msg(recipe)
                        self.handle_duplicates(recipe, import_duplicates)
            except BadZipFile:
                il.msg += 'ERROR ' + _('Importer expected a .zip file. Did you choose the correct importer type for your data ?') + '\n'
            except Exception as e:
                msg = 'ERROR ' + _('An unexpected error occurred during the import. Please make sure you have uploaded a valid file.') + '\n' + str(e) + '\n'
                self.handle_exception(e, log=il, message=msg)

            if len(self.ignored_recipes) > 0:
                il.msg += '\n' + _('The following recipes were ignored because they already existed:') + ' ' + ', '.join(self.ignored_recipes) + '\n\n'

            il.keyword = self.keyword
            il.msg += (_('Imported %s recipes.') % Recipe.objects.filter(keywords=self.keyword).count()) + '\n'
            il.running = False
            il.save()

    def handle_duplicates(self, recipe, import_duplicates):
        """
        Checks if a recipe is already present, if so deletes it
        :param recipe: Recipe object
        :param import_duplicates: if duplicates should be imported
        """
        if Recipe.objects.filter(space=self.request.space, name=recipe.name).count() > 1 and not import_duplicates:
            self.ignored_recipes.append(recipe.name)
            recipe.delete()

    def import_recipe_image(self, recipe, image_file, filetype='.jpeg'):
        """
        Adds an image to a recipe naming it correctly
        :param recipe: Recipe object
        :param image_file: ByteIO stream containing the image
        :param filetype: legacy file extension argument; the stored extension is derived from image content
        """
        img, extension = handle_image(self.request, File(image_file, name='image'))
        if img is not None:
            recipe.image = File(img, name=f'{uuid.uuid4()}_{recipe.pk}{extension}')
            recipe.save()

    def get_recipe_from_file(self, file):
        """
        Takes any file like object and converts it into a recipe
        :param file: ByteIO or any file like object, depends on provider
        :return: Recipe object
        """
        raise NotImplementedError('Method not implemented in integration')

    def split_recipe_file(self, file):
        """
        Takes a file that contains multiple recipes and splits it into a list of strings of various formats (e.g. json, text, ..)
        :param file: ByteIO or any file like object, depends on provider
        :return: list of strings
        """
        raise NotImplementedError('Method not implemented in integration')

    def get_file_from_recipe(self, recipe):
        """
        Takes a recipe object and converts it to a string (depending on the format)
        returns both the filename of the exported file and the file contents
        :param recipe: Recipe object that should be converted
        :returns:
            - name - file name in export
            - data - string content for file to get created in export zip
        """
        raise NotImplementedError('Method not implemented in integration')

    def get_files_from_recipes(self, recipes, el, cookie):
        """
        Takes a list of recipe object and converts it to a array containing each file.
        Each file is represented as an array [filename, data] where data is a string of the content of the file.
        :param recipe: Recipe object that should be converted
        :returns:
            [[filename, data], ...]
        """
        raise NotImplementedError('Method not implemented in integration')

    @staticmethod
    def handle_exception(exception, log=None, message=''):
        if log:
            if message:
                log.msg += message
            else:
                log.msg += exception.msg
        if DEBUG:
            traceback.print_exc()

    def get_export_file_name(self, format='zip'):
        return "export_{}.{}".format(timezone.now().strftime("%Y-%m-%d"), format)

    def get_recipe_processed_msg(self, recipe):
        return f'{recipe.pk} - {recipe.name} \n'
